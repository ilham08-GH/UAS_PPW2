"""
bibliometric_engine.py
Mesin Analisis Referensi, Jaringan Sitasi, Kopling Bibliografis & Ko-Sitasi:
1. Ekstraksi daftar referensi tiap paper dari OpenAlex (+ fallback Semantic Scholar) dengan cache.
2. Ringkasan Kositasi (6 KPI + Top 20 Referensi Paling Sering Dikutip + Top 20 Pasangan Kositasi + Top Jurnal Kositasi).
3. Peta Kositasi (Co-Citation Network lengkap dengan bobot & Cosine similarity).
4. Jaringan Sitasi (Graf Berarah: paper korpus biru + referensi kunci oranye >= 2 sitasi maks 120 + sitasi antar-korpus).
5. Kopling Bibliografis (Bibliographic Coupling antar paper korpus + klaster Louvain/Modularity).
6. Tabel Pasangan Kositasi (500 pasangan teratas dengan skor Kositasi dan Cosine).
"""

import datetime as dt
import hashlib
import itertools
import json
import math
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

import networkx as nx
import pandas as pd
import requests
from networkx.algorithms import community

EMAIL_KONTAK = "230411100113@student.trunojoyo.ac.id"
OPENALEX_WORKS_URL = "https://api.openalex.org/works"
S2_PAPER_URL = "https://api.semanticscholar.org/graph/v1/paper"

CLUSTER_COLORS = [
    "#2563eb",  # Biru
    "#f97316",  # Oranye
    "#10b981",  # Hijau Emerald
    "#eab308",  # Kuning/Amber
    "#8b5cf6",  # Ungu
    "#06b6d4",  # Cyan
    "#ec4899",  # Pink
]


def norm_doi(doi: str) -> str:
    if not doi:
        return ""
    doi = str(doi).strip().lower()
    return re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", doi)


def norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())


def short_author_year(authors: str, year: str, is_openalex: bool = False) -> str:
    lead = "Anon"
    if authors:
        first = str(authors).split(";")[0].strip()
        if "," in first:
            lead = first.split(",")[0].strip()
        elif is_openalex:
            parts = first.split()
            if len(parts) == 1:
                m_camel = re.match(r"^([A-Z][a-z]+)[A-Z][a-z]+", parts[0])
                lead = m_camel.group(1) if m_camel else parts[0]
            else:
                lead = parts[-1]
        else:
            lead = first.split()[0] if first.split() else first
    yr = str(year).strip() if year else "n.d."
    return f"{lead} ({yr or 'n.d.'})"


def cache_get(cache_dir: Path, key: str):
    p = cache_dir / f"{hashlib.md5(key.encode()).hexdigest()}.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return None


def cache_put(cache_dir: Path, key: str, data):
    cache_dir.mkdir(parents=True, exist_ok=True)
    p = cache_dir / f"{hashlib.md5(key.encode()).hexdigest()}.json"
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def fetch_openalex_works_by_dois(session: requests.Session, dois: list[str], cache_dir: Path) -> dict:
    result_map = {}
    clean_dois = [d for d in dois if d]
    for i in range(0, len(clean_dois), 25):
        batch = clean_dois[i : i + 25]
        filter_val = "|".join(f"https://doi.org/{d}" for d in batch)
        key = f"oa_refs|{filter_val}"
        data = cache_get(cache_dir, key)
        if data is None:
            params = {
                "filter": f"doi:{filter_val}",
                "per-page": 50,
                "select": "id,doi,title,publication_year,authorships,primary_location,referenced_works,cited_by_count",
                "mailto": EMAIL_KONTAK,
            }
            try:
                resp = session.get(OPENALEX_WORKS_URL, params=params, timeout=25)
                if resp.status_code == 200:
                    data = resp.json()
                    cache_put(cache_dir, key, data)
                else:
                    data = {"results": []}
            except Exception:
                data = {"results": []}
            time.sleep(0.12)
        for w in data.get("results", []):
            d = norm_doi(w.get("doi", ""))
            if d:
                result_map[d] = w
    return result_map


def fetch_s2_references_fallback(session: requests.Session, doi: str, cache_dir: Path) -> list[dict]:
    """Ambil daftar referensi dari Semantic Scholar jika OpenAlex tidak memiliki referenced_works."""
    if not doi:
        return []
    key = f"s2_refs|{doi}"
    data = cache_get(cache_dir, key)
    if data is None:
        url = f"{S2_PAPER_URL}/DOI:{doi}"
        try:
            resp = session.get(
                url,
                params={"fields": "references.paperId,references.title,references.year,references.authors,references.venue,references.externalIds"},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                cache_put(cache_dir, key, data)
            else:
                data = {"references": []}
                cache_put(cache_dir, key, data)
            time.sleep(0.5)
        except Exception:
            return []
    return data.get("references") or []


def fetch_openalex_metadata_for_ids(session: requests.Session, oa_ids: list[str], cache_dir: Path) -> dict:
    meta_map = {}
    unique_ids = sorted(set(oa_ids))
    for i in range(0, len(unique_ids), 40):
        batch = unique_ids[i : i + 40]
        short_ids = [oid.replace("https://openalex.org/", "") for oid in batch]
        filter_val = "|".join(short_ids)
        key = f"oa_meta|{filter_val}"
        data = cache_get(cache_dir, key)
        if data is None:
            params = {
                "filter": f"ids.openalex:{filter_val}",
                "per-page": 50,
                "select": "id,doi,title,publication_year,authorships,primary_location,cited_by_count",
                "mailto": EMAIL_KONTAK,
            }
            try:
                resp = session.get(OPENALEX_WORKS_URL, params=params, timeout=25)
                if resp.status_code == 200:
                    data = resp.json()
                    cache_put(cache_dir, key, data)
                else:
                    data = {"results": []}
            except Exception:
                data = {"results": []}
            time.sleep(0.12)
        for w in data.get("results", []):
            wid = w.get("id")
            if wid:
                auths = []
                for a in (w.get("authorships") or [])[:4]:
                    name = (a.get("author") or {}).get("display_name", "")
                    if name:
                        auths.append(name)
                src = ((w.get("primary_location") or {}).get("source") or {}).get("display_name", "")
                meta_map[wid] = {
                    "id": wid,
                    "doi": norm_doi(w.get("doi", "")),
                    "title": w.get("title") or "(Judul tidak tersedia)",
                    "year": str(w.get("publication_year") or "n.d."),
                    "authors": "; ".join(auths) if auths else "Anon",
                    "journal": src or "-",
                    "cited_by_count": int(w.get("cited_by_count") or 0),
                    "is_openalex": True,
                }
    return meta_map


STOPWORDS_TEMA = {
    "a", "an", "the", "of", "for", "and", "in", "on", "to", "with", "using", "based",
    "from", "by", "as", "at", "into", "via", "under", "over", "new", "study", "analysis",
    "approach", "method", "methods", "model", "models", "modeling", "prediction",
    "forecasting", "data", "system", "review", "machine", "learning", "deep", "neural",
    "network", "networks", "time", "series", "application", "applications", "hybrid",
}


def suggest_cluster_theme(titles: list[str]) -> str:
    """Cari benang merah kata kunci topik utama dari judul anggota klaster (Slide 21)."""
    words = Counter()
    for t in titles:
        tokens = re.findall(r"[A-Za-z][A-Za-z0-9\-]{2,}", t or "")
        seen_in_title = set()
        for tok in tokens:
            low = tok.lower()
            if low in STOPWORDS_TEMA or len(low) < 3:
                continue
            if low not in seen_in_title:
                seen_in_title.add(low)
                words[tok if tok.isupper() else low.capitalize()] += 1
    top_terms = [w for w, _ in words.most_common(3)]
    return ", ".join(top_terms) if top_terms else "Tema Umum"


def compute_network_metrics_and_clusters(G: nx.Graph, node_clusters: dict, is_cocit: bool = True) -> dict:
    """Hitung metrik jaringan Slide 20 (Degree, Weighted Degree, Betweenness, Modularity, Density) & Tabel Klaster."""
    n_nodes = G.number_of_nodes()
    n_edges = G.number_of_edges()
    density = round(nx.density(G), 4) if n_nodes > 1 else 0.0

    deg_map = dict(G.degree())
    wdeg_map = dict(G.degree(weight="weight"))
    if n_nodes > 2 and n_edges > 0:
        bet_map = nx.betweenness_centrality(G, weight="weight")
    else:
        bet_map = {n: 0.0 for n in G.nodes()}

    by_cluster = defaultdict(list)
    for n in G.nodes():
        by_cluster[node_clusters.get(n, 0)].append(n)

    comms_list = [set(members) for members in by_cluster.values() if members]
    try:
        modularity = round(nx.community.modularity(G, comms_list, weight="weight"), 4) if n_edges > 0 and len(comms_list) > 0 else 0.0
    except Exception:
        modularity = 0.0

    cluster_table = []
    for cid in sorted(by_cluster.keys()):
        members = by_cluster[cid]
        # Urutkan anggota dari yang paling berpengaruh (Slide 21 langkah 1)
        members_sorted = sorted(
            members,
            key=lambda n: (G.nodes[n].get("cited_by", 0) if is_cocit else wdeg_map.get(n, 0), wdeg_map.get(n, 0)),
            reverse=True,
        )
        top_titles = [G.nodes[n].get("title") or G.nodes[n].get("title_full", "") for n in members_sorted[:10]]
        theme = suggest_cluster_theme(top_titles)
        key_works = [G.nodes[n].get("label", str(n)) for n in members_sorted[:3]]
        bridge_id = max(members, key=lambda n: bet_map.get(n, 0.0))
        cluster_table.append({
            "cluster_no": cid + 1,
            "color": CLUSTER_COLORS[cid % len(CLUSTER_COLORS)],
            "theme": theme,
            "member_count": len(members),
            "key_works": ", ".join(key_works),
            "bridge_label": G.nodes[bridge_id].get("label", str(bridge_id)),
            "bridge_betweenness": round(bet_map.get(bridge_id, 0.0), 4),
        })

    top_bridges = []
    for n in sorted(G.nodes(), key=lambda x: bet_map.get(x, 0.0), reverse=True)[:5]:
        bval = round(bet_map.get(n, 0.0), 4)
        if bval > 0:
            top_bridges.append({
                "label": G.nodes[n].get("label", str(n)),
                "title": G.nodes[n].get("title") or G.nodes[n].get("title_full", ""),
                "cluster": node_clusters.get(n, 0) + 1,
                "betweenness": bval,
                "degree": deg_map.get(n, 0),
                "weighted_degree": int(wdeg_map.get(n, 0)),
            })

    return {
        "density": density,
        "modularity": modularity,
        "deg_map": deg_map,
        "wdeg_map": wdeg_map,
        "bet_map": bet_map,
        "cluster_table": cluster_table,
        "top_bridges": top_bridges,
    }


def detect_louvain_clusters(G: nx.Graph) -> dict:
    if G.number_of_nodes() == 0:
        return {}
    if G.number_of_edges() == 0:
        return {n: 0 for n in G.nodes()}
    try:
        comms = list(community.louvain_communities(G, weight="weight", seed=42))
    except Exception:
        comms = list(community.greedy_modularity_communities(G, weight="weight"))
    # Urutkan klaster dari ukuran terbesar agar warna konsisten
    comms.sort(key=len, reverse=True)
    node_cluster = {}
    for cid, cset in enumerate(comms):
        for n in cset:
            node_cluster[n] = cid
    return node_cluster


def run_bibliometric_pipeline(csv_path: Path, cache_dir: Path, metadata_csv_path: Path | None = None) -> dict:
    """Pipeline lengkap: mendukung input format 'referensi_per_paper.csv' (hasil ekstrak) maupun 'hasil_gabungan.csv' (hasil crawl)."""
    df = pd.read_csv(csv_path, encoding="utf-8-sig", dtype=str).fillna("")
    cols_lower = {c.strip().lower(): c for c in df.columns}
    is_ref_per_paper = (
        ("doi_paper" in cols_lower or "judul_paper" in cols_lower)
        and ("ref_judul" in cols_lower or "ref_doi" in cols_lower or "ref_openalex_id" in cols_lower)
    )

    session = requests.Session()
    session.headers["User-Agent"] = f"slr-bibliometric/1.0 (mailto:{EMAIL_KONTAK})"

    paper_records = []
    paper_to_refs = {}  # pid -> list of canonical ref_ids
    all_ref_ids = []
    ref_meta_fallback = {}
    oa_id_to_pid = {}
    doi_to_pid = {}
    title_to_pid = {}

    oa_ref_papers = 0
    s2_ref_papers = 0

    if is_ref_per_paper:
        # Opsional: baca metadata penulis/tahun korpus jika ada hasil_gabungan.csv
        corpus_lookup = {}
        if metadata_csv_path and metadata_csv_path.exists():
            try:
                mdf = pd.read_csv(metadata_csv_path, encoding="utf-8-sig").fillna("")
                for _, mr in mdf.iterrows():
                    md = norm_doi(mr.get("doi", ""))
                    if md:
                        corpus_lookup[md] = mr
            except Exception:
                pass

        c_doi_p = cols_lower.get("doi_paper")
        c_tit_p = cols_lower.get("judul_paper")
        c_ref_doi = cols_lower.get("ref_doi")
        c_ref_tit = cols_lower.get("ref_judul")
        c_ref_aut = cols_lower.get("ref_penulis")
        c_ref_yr = cols_lower.get("ref_tahun")
        c_ref_jur = cols_lower.get("ref_jurnal")
        c_ref_oaid = cols_lower.get("ref_openalex_id")
        c_src = cols_lower.get("sumber_ref") or cols_lower.get("sumber")

        grouped = {}
        order_keys = []
        for _, row in df.iterrows():
            pd_doi = norm_doi(row.get(c_doi_p, "")) if c_doi_p else ""
            pd_title = str(row.get(c_tit_p, "")).strip() if c_tit_p else ""
            pkey = pd_doi or norm_title(pd_title)
            if not pkey:
                continue
            if pkey not in grouped:
                grouped[pkey] = {"doi": pd_doi, "title": pd_title, "rows": []}
                order_keys.append(pkey)
            grouped[pkey]["rows"].append(row)

        for idx, pkey in enumerate(order_keys):
            pid = f"P{idx + 1:03d}"
            g = grouped[pkey]
            d = g["doi"]
            ptitle = g["title"]
            nt = norm_title(ptitle)
            if d:
                doi_to_pid[d] = pid
            if nt:
                title_to_pid[nt] = pid

            m_corp = corpus_lookup.get(d, {})
            p_authors = str(m_corp.get("authors", "")).strip() if isinstance(m_corp, (dict, pd.Series)) else ""
            p_year = str(m_corp.get("year", "")).strip() if isinstance(m_corp, (dict, pd.Series)) else ""
            p_journal = str(m_corp.get("journal", "")).strip() if isinstance(m_corp, (dict, pd.Series)) else ""
            p_label = short_author_year(p_authors, p_year, is_openalex=False) if p_authors else (ptitle[:26] + ("..." if len(ptitle) > 26 else ""))

            refs = []
            sources_seen = set()
            for row in g["rows"]:
                r_oaid = str(row.get(c_ref_oaid, "")).strip() if c_ref_oaid else ""
                r_doi = norm_doi(row.get(c_ref_doi, "")) if c_ref_doi else ""
                r_tit = str(row.get(c_ref_tit, "")).strip() if c_ref_tit else ""
                r_aut = str(row.get(c_ref_aut, "")).strip() if c_ref_aut else ""
                r_yr = str(row.get(c_ref_yr, "")).strip() if c_ref_yr else ""
                if r_yr.endswith(".0") and r_yr[:-2].isdigit():
                    r_yr = r_yr[:-2]
                r_jur = str(row.get(c_ref_jur, "")).strip() if c_ref_jur else ""
                r_src = str(row.get(c_src, "")).strip() if c_src else ""

                if r_src:
                    for part in r_src.split(";"):
                        if part.strip():
                            sources_seen.add(part.strip())

                if r_oaid and r_oaid != "-":
                    rid = r_oaid if r_oaid.startswith("http") else f"https://openalex.org/{r_oaid}"
                elif r_doi:
                    rid = f"doi:{r_doi}"
                elif r_tit:
                    rid = f"ref:{norm_title(r_tit)[:64]}_{r_yr}"
                else:
                    continue

                refs.append(rid)
                if rid not in ref_meta_fallback or (not ref_meta_fallback[rid]["title"] and r_tit):
                    ref_meta_fallback[rid] = {
                        "id": rid,
                        "doi": r_doi,
                        "title": r_tit or "(Judul tidak tersedia)",
                        "year": r_yr or "n.d.",
                        "authors": r_aut or "Anon",
                        "journal": r_jur or "-",
                        "cited_by_count": 0,
                        "is_openalex": True,
                    }

            if any("openalex" in s.lower() for s in sources_seen):
                oa_ref_papers += 1
            elif any("semantic" in s.lower() for s in sources_seen):
                s2_ref_papers += 1
            elif refs:
                oa_ref_papers += 1

            uniq_paper_refs = list(dict.fromkeys(refs))
            paper_to_refs[pid] = uniq_paper_refs
            all_ref_ids.extend(uniq_paper_refs)

            paper_records.append({
                "paper_id": pid,
                "label": p_label,
                "title": ptitle,
                "authors": p_authors or "-",
                "year": p_year or "-",
                "journal": p_journal or "-",
                "doi": d,
                "oa_id": "",
                "ref_source": "; ".join(sorted(sources_seen)) if sources_seen else "CSV",
                "ref_count": len(uniq_paper_refs),
            })

        ref_freq = Counter(all_ref_ids)
        ref_meta = dict(ref_meta_fallback)
    else:
        dois = [norm_doi(d) for d in df.get("doi", pd.Series([], dtype=str)).tolist()]
        oa_works = fetch_openalex_works_by_dois(session, dois, cache_dir)

        for idx, row in df.iterrows():
            pid = f"P{idx + 1:03d}"
            d = norm_doi(row.get("doi", ""))
            nt = norm_title(row.get("title", ""))
            if d:
                doi_to_pid[d] = pid
            if nt:
                title_to_pid[nt] = pid

            oa_obj = oa_works.get(d, {})
            oa_id = oa_obj.get("id", "")
            if oa_id:
                oa_id_to_pid[oa_id] = pid

            refs = list(oa_obj.get("referenced_works") or [])
            ref_source = ""
            if refs:
                oa_ref_papers += 1
                ref_source = "OpenAlex"
            elif d:
                s2_refs = fetch_s2_references_fallback(session, d, cache_dir)
                if s2_refs:
                    s2_ref_papers += 1
                    ref_source = "Semantic Scholar"
                    for sr in s2_refs:
                        ext = sr.get("externalIds") or {}
                        s_doi = norm_doi(ext.get("DOI", ""))
                        s_pid = sr.get("paperId") or norm_title(sr.get("title", ""))
                        if not s_pid and not s_doi:
                            continue
                        rid = f"s2:{s_doi or s_pid}"
                        refs.append(rid)
                        if rid not in ref_meta_fallback:
                            auths = "; ".join(a.get("name", "") for a in (sr.get("authors") or [])[:4] if a.get("name"))
                            ref_meta_fallback[rid] = {
                                "id": rid,
                                "doi": s_doi,
                                "title": sr.get("title") or "(Judul tidak tersedia)",
                                "year": str(sr.get("year") or "n.d."),
                                "authors": auths or "Anon",
                                "journal": sr.get("venue") or "-",
                                "cited_by_count": 0,
                                "is_openalex": True,
                            }

            uniq_paper_refs = list(dict.fromkeys(refs))
            paper_to_refs[pid] = uniq_paper_refs
            all_ref_ids.extend(uniq_paper_refs)

            paper_records.append({
                "paper_id": pid,
                "label": short_author_year(row.get("authors", ""), row.get("year", ""), is_openalex=False),
                "title": row.get("title", ""),
                "authors": row.get("authors", ""),
                "year": str(row.get("year", "")),
                "journal": row.get("journal", ""),
                "doi": d,
                "oa_id": oa_id,
                "ref_source": ref_source or "-",
                "ref_count": len(uniq_paper_refs),
            })

        ref_freq = Counter(all_ref_ids)
        oa_ids_to_fetch = [rid for rid in ref_freq.keys() if rid.startswith("https://openalex.org/")]
        ref_meta = fetch_openalex_metadata_for_ids(session, oa_ids_to_fetch, cache_dir)
        ref_meta.update(ref_meta_fallback)

    total_papers = len(paper_records)
    papers_with_refs = sum(1 for p in paper_records if p["ref_count"] > 0)
    total_citations_out = len(all_ref_ids)
    unique_refs = len(ref_freq)
    refs_ge2_ids = [rid for rid, cnt in ref_freq.items() if cnt >= 2]

    def get_ref_info(rid):
        m = ref_meta.get(rid)
        if m:
            lbl = short_author_year(m["authors"], m["year"], is_openalex=m.get("is_openalex", True))
            return {
                "id": rid,
                "label": lbl,
                "title": m["title"],
                "authors": m["authors"],
                "year": m["year"],
                "journal": m["journal"],
                "doi": m["doi"],
                "cited_by": ref_freq[rid],
            }
        return {
            "id": rid,
            "label": rid.split("/")[-1],
            "title": "(Metadata belum tersedia)",
            "authors": "-",
            "year": "n.d.",
            "journal": "-",
            "doi": "",
            "cited_by": ref_freq[rid],
        }

    # =========================================================================
    # 1. RINGKASAN KOSITASI: Top Referensi & Top Pasangan & Top Jurnal
    # =========================================================================
    top_cited_refs = []
    for rid, cnt in ref_freq.most_common(25):
        info = get_ref_info(rid)
        top_cited_refs.append(info)

    # Pasangan kositasi dari seluruh referensi yang dikutip >= 2x (atau >=1 jika korpus sangat kecil)
    scope_cocit_ids = set(refs_ge2_ids) if len(refs_ge2_ids) >= 2 else {rid for rid, _ in ref_freq.most_common(50)}
    cocit_pair_counts = Counter()
    cocit_pair_papers = defaultdict(list)

    for p in paper_records:
        pid = p["paper_id"]
        rset = sorted(set(paper_to_refs[pid]) & scope_cocit_ids)
        for r1, r2 in itertools.combinations(rset, 2):
            cocit_pair_counts[(r1, r2)] += 1
            cocit_pair_papers[(r1, r2)].append(pid)

    all_cocit_pairs = []
    for (r1, r2), freq in cocit_pair_counts.most_common(500):
        i1, i2 = get_ref_info(r1), get_ref_info(r2)
        denom = math.sqrt(ref_freq[r1] * ref_freq[r2])
        cos_sim = round(freq / denom, 4) if denom > 0 else 0.0
        all_cocit_pairs.append({
            "ref1_id": r1,
            "ref1_label": i1["label"],
            "ref1_title": i1["title"],
            "ref1_journal": i1["journal"],
            "ref1_citations": ref_freq[r1],
            "ref2_id": r2,
            "ref2_label": i2["label"],
            "ref2_title": i2["title"],
            "ref2_journal": i2["journal"],
            "ref2_citations": ref_freq[r2],
            "kositasi": freq,
            "cosine": cos_sim,
            "papers": cocit_pair_papers[(r1, r2)],
        })

    # Top Jurnal Kositasi (agregasi jurnal referensi yang sering dikositasi)
    journal_citations = Counter()
    journal_citing_papers = defaultdict(set)
    journal_cocit_score = Counter()
    for p in paper_records:
        pid = p["paper_id"]
        j_list = []
        for rid in paper_to_refs[pid]:
            if rid in ref_meta:
                jname = ref_meta[rid]["journal"]
                if jname and jname != "-":
                    journal_citations[jname] += 1
                    journal_citing_papers[jname].add(pid)
                    j_list.append(jname)
        for j1, j2 in itertools.combinations(sorted(set(j_list)), 2):
            journal_cocit_score[j1] += 1
            journal_cocit_score[j2] += 1

    top_journals = []
    for jname, cit in journal_citations.most_common(20):
        top_journals.append({
            "journal": jname,
            "citations": cit,
            "citing_papers": len(journal_citing_papers[jname]),
            "cocit_score": journal_cocit_score[jname],
        })
    top_journals.sort(key=lambda x: (x["cocit_score"], x["citations"]), reverse=True)

    # =========================================================================
    # 2. PETA KOSITASI (Co-Citation Graph Data)
    # =========================================================================
    # Batasi node graf kositasi ke maksimal 100 referensi teratas agar interaktif & responsif
    cocit_graph_ids = [rid for rid, _ in ref_freq.most_common(100) if rid in scope_cocit_ids]
    G_cocit = nx.Graph()
    for rid in cocit_graph_ids:
        info = get_ref_info(rid)
        G_cocit.add_node(rid, **info)

    for pair in all_cocit_pairs:
        r1, r2 = pair["ref1_id"], pair["ref2_id"]
        if r1 in G_cocit and r2 in G_cocit:
            G_cocit.add_edge(r1, r2, weight=pair["kositasi"], cosine=pair["cosine"])

    cocit_clusters = detect_louvain_clusters(G_cocit)
    cocit_stats = compute_network_metrics_and_clusters(G_cocit, cocit_clusters, is_cocit=True)
    cocit_nodes_payload = []
    for rid, attrs in G_cocit.nodes(data=True):
        cid = cocit_clusters.get(rid, 0)
        cocit_nodes_payload.append({
            "id": rid,
            "label": attrs["label"],
            "title_full": attrs["title"],
            "authors": attrs["authors"],
            "year": attrs["year"],
            "journal": attrs["journal"],
            "doi": attrs["doi"],
            "cited_by": attrs["cited_by"],
            "degree": int(cocit_stats["deg_map"].get(rid, 0)),
            "weighted_degree": int(cocit_stats["wdeg_map"].get(rid, 0)),
            "betweenness": round(float(cocit_stats["bet_map"].get(rid, 0.0)), 4),
            "cluster": cid,
            "color": CLUSTER_COLORS[cid % len(CLUSTER_COLORS)],
        })
    cocit_edges_payload = [
        {"from": u, "to": v, "weight": d["weight"], "cosine": d["cosine"]}
        for u, v, d in G_cocit.edges(data=True)
    ]

    # =========================================================================
    # 3. JARINGAN SITASI (Citation Network: Corpus Papers + Refs >=2x maks 120)
    # =========================================================================
    # Simpul biru = paper hasil kueri; Simpul oranye = referensi yang dikutip >= 2 paper korpus (maks 120)
    cit_ref_ids = [rid for rid, _ in ref_freq.most_common(120) if rid in refs_ge2_ids and rid not in oa_id_to_pid]
    cit_nodes_payload = []
    cit_edges_payload = []
    intra_corpus_count = 0

    for p in paper_records:
        cit_nodes_payload.append({
            "id": p["paper_id"],
            "label": p["label"],
            "title_full": p["title"],
            "authors": p["authors"],
            "year": p["year"],
            "journal": p["journal"],
            "doi": p["doi"],
            "node_type": "corpus",
            "ref_count": p["ref_count"],
            "color": "#2563eb",
        })

    for rid in cit_ref_ids:
        info = get_ref_info(rid)
        cit_nodes_payload.append({
            "id": rid,
            "label": info["label"],
            "title_full": info["title"],
            "authors": info["authors"],
            "year": info["year"],
            "journal": info["journal"],
            "doi": info["doi"],
            "node_type": "reference",
            "cited_by": info["cited_by"],
            "color": "#f97316",
        })

    cit_ref_set = set(cit_ref_ids)
    for p in paper_records:
        pid = p["paper_id"]
        for rid in paper_to_refs[pid]:
            # Cek apakah referensi adalah paper lain di dalam korpus
            target_corpus_pid = oa_id_to_pid.get(rid)
            if not target_corpus_pid and rid in ref_meta:
                rdoi = ref_meta[rid].get("doi", "")
                if rdoi and rdoi in doi_to_pid:
                    target_corpus_pid = doi_to_pid[rdoi]
            if target_corpus_pid and target_corpus_pid != pid:
                intra_corpus_count += 1
                cit_edges_payload.append({
                    "from": pid,
                    "to": target_corpus_pid,
                    "edge_type": "intra",
                })
            elif rid in cit_ref_set:
                cit_edges_payload.append({
                    "from": pid,
                    "to": rid,
                    "edge_type": "external",
                })

    # =========================================================================
    # 4. KOPLING BIBLIOGRAFIS (Paper-to-Paper Graph based on Shared References)
    # =========================================================================
    G_bc = nx.Graph()
    for p in paper_records:
        G_bc.add_node(p["paper_id"], **p)

    bc_edges_payload = []
    for p1, p2 in itertools.combinations(paper_records, 2):
        id1, id2 = p1["paper_id"], p2["paper_id"]
        s1, s2 = set(paper_to_refs[id1]), set(paper_to_refs[id2])
        shared = s1 & s2
        if shared:
            G_bc.add_edge(id1, id2, weight=len(shared))
            shared_labels = [get_ref_info(r)["label"] for r in sorted(shared, key=lambda x: ref_freq[x], reverse=True)[:8]]
            bc_edges_payload.append({
                "from": id1,
                "to": id2,
                "weight": len(shared),
                "shared_sample": shared_labels,
            })

    bc_clusters = detect_louvain_clusters(G_bc)
    bc_stats = compute_network_metrics_and_clusters(G_bc, bc_clusters, is_cocit=False)
    bc_nodes_payload = []
    for pid, attrs in G_bc.nodes(data=True):
        cid = bc_clusters.get(pid, 0)
        bc_nodes_payload.append({
            "id": pid,
            "label": attrs["label"],
            "title_full": attrs["title"],
            "authors": attrs["authors"],
            "year": attrs["year"],
            "journal": attrs["journal"],
            "doi": attrs["doi"],
            "ref_count": attrs["ref_count"],
            "degree": G_bc.degree(pid),
            "weighted_degree": int(bc_stats["wdeg_map"].get(pid, 0)),
            "betweenness": round(float(bc_stats["bet_map"].get(pid, 0.0)), 4),
            "cluster": cid,
            "color": CLUSTER_COLORS[cid % len(CLUSTER_COLORS)],
        })

    # Map paper -> daftar kutipan untuk inspector di UI
    paper_citations_detail = {}
    for p in paper_records:
        pid = p["paper_id"]
        cited_items = []
        for rid in paper_to_refs[pid]:
            if rid in ref_meta or rid in scope_cocit_ids:
                cited_items.append(get_ref_info(rid))
        cited_items.sort(key=lambda x: x["cited_by"], reverse=True)
        paper_citations_detail[pid] = cited_items[:30]

    # =========================================================================
    # 5. TABEL REFERENSI PER PAPER (Format Excel Dosen: 1 baris = 1 sitasi)
    # =========================================================================
    referensi_per_paper = []
    for p in paper_records:
        pid = p["paper_id"]
        for no_ref, rid in enumerate(paper_to_refs[pid], start=1):
            m = ref_meta.get(rid, {})
            short_id = rid.replace("https://openalex.org/", "").replace("s2:", "")
            referensi_per_paper.append({
                "doi_paper": p["doi"],
                "judul_paper": p["title"],
                "no_ref": no_ref,
                "ref_doi": m.get("doi", ""),
                "ref_judul": m.get("title", ""),
                "ref_penulis": m.get("authors", ""),
                "ref_tahun": m.get("year", ""),
                "ref_jurnal": m.get("journal", ""),
                "ref_openalex_id": short_id,
                "sumber_ref": p["ref_source"],
            })

    # =========================================================================
    # 6. ANALISIS DESKRIPTIF: SEBARAN TAHUN REFERENSI (Slide 15)
    # =========================================================================
    year_buckets = Counter()
    numeric_years = []
    for r in referensi_per_paper:
        yr_str = str(r.get("ref_tahun", "")).strip()
        if yr_str.endswith(".0") and yr_str[:-2].isdigit():
            yr_str = yr_str[:-2]
        m_yr = re.search(r"\b(1[89]\d{2}|20[0-3]\d)\b", yr_str)
        if m_yr:
            yr = int(m_yr.group(1))
            numeric_years.append(yr)
            if yr < 2000:
                year_buckets["< 2000"] += 1
            elif yr <= 2009:
                year_buckets["2000–2009"] += 1
            elif yr <= 2014:
                year_buckets["2010–2014"] += 1
            elif yr <= 2019:
                year_buckets["2015–2019"] += 1
            elif yr <= 2022:
                year_buckets["2020–2022"] += 1
            else:
                year_buckets["2023–2026"] += 1

    bucket_order = ["< 2000", "2000–2009", "2010–2014", "2015–2019", "2020–2022", "2023–2026"]
    ref_year_dist = [{"label": b, "count": year_buckets.get(b, 0)} for b in bucket_order]
    numeric_years.sort()
    median_ref_year = numeric_years[len(numeric_years) // 2] if numeric_years else "-"

    generated_at = dt.datetime.now().strftime("%Y-%m-%d %H:%M")

    return {
        "meta": {
            "total_papers": total_papers,
            "papers_with_refs": papers_with_refs,
            "oa_papers": oa_ref_papers,
            "s2_papers": s2_ref_papers,
            "generated_at": generated_at,
            "total_citations_out": total_citations_out,
            "unique_refs": unique_refs,
            "refs_ge2": len(refs_ge2_ids),
            "total_cocit_pairs": len(cocit_pair_counts),
            "intra_corpus_citations": intra_corpus_count,
            "median_ref_year": median_ref_year,
        },
        "ref_year_dist": ref_year_dist,
        "top_cited_refs": top_cited_refs[:20],
        "top_cocit_pairs_bar": all_cocit_pairs[:20],
        "top_journals": top_journals[:20],
        "table_cocit_pairs": all_cocit_pairs,  # up to 500
        "referensi_per_paper": referensi_per_paper,
        "cocit_metrics": {
            "modularity": cocit_stats["modularity"],
            "density": cocit_stats["density"],
            "clusters": cocit_stats["cluster_table"],
            "bridges": cocit_stats["top_bridges"],
        },
        "coupling_metrics": {
            "modularity": bc_stats["modularity"],
            "density": bc_stats["density"],
            "clusters": bc_stats["cluster_table"],
            "bridges": bc_stats["top_bridges"],
        },
        "cocit_graph": {
            "nodes": cocit_nodes_payload,
            "edges": cocit_edges_payload,
        },
        "citation_graph": {
            "nodes": cit_nodes_payload,
            "edges": cit_edges_payload,
            "paper_citations": paper_citations_detail,
        },
        "coupling_graph": {
            "nodes": bc_nodes_payload,
            "edges": bc_edges_payload,
        },
    }
