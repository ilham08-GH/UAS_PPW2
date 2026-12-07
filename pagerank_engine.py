"""
pagerank_engine.py
Mesin Web Structure Mining: BFS Web Crawler, Directed Graph, PageRank,
Deteksi Komunitas Louvain, & Analisis Sentralitas (In-Degree, Out-Degree, Betweenness).
"""

import json
import time
from collections import deque
from pathlib import Path
from urllib.parse import urljoin, urlparse

import networkx as nx
import requests
import urllib3
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

CLUSTER_COLORS = [
    "#b85d38",  # Rust Terracotta
    "#3b6e5c",  # Industrial Forest Green
    "#d48c29",  # Mustard Ochre
    "#2f5266",  # Slate Petrol
    "#8c3f4d",  # Faded Crimson
    "#6b5b3e",  # Olive Bark
    "#4a6b82",  # Steel Blue
    "#a35c37",  # Burnt Sienna
    "#526b44",  # Moss Stamp
    "#7a496b",  # Vintage Plum
    "#9c6b30",  # Raw Umber
    "#3d5a58",  # Deep Teal
]


def compute_pagerank_with_iter(G: nx.DiGraph, alpha: float = 0.85, max_iter: int = 100, tol: float = 1e-6):
    """Hitung PageRank dengan Power Iteration dan catat iterasi konvergensinya."""
    nodes = list(G.nodes())
    n = len(nodes)
    if n == 0:
        return {}, 0

    pr = {node: 1.0 / n for node in nodes}
    iters = 0
    for step in range(1, max_iter + 1):
        iters = step
        pr_new = {}
        dangling_sum = sum(pr[node] for node in nodes if G.out_degree(node) == 0)
        dangling_contrib = alpha * dangling_sum / n
        for v in nodes:
            in_sum = sum(pr[u] / G.out_degree(u) for u in G.predecessors(v) if G.out_degree(u) > 0)
            pr_new[v] = (1.0 - alpha) / n + alpha * in_sum + dangling_contrib
        diff = sum(abs(pr_new[node] - pr[node]) for node in nodes)
        pr = pr_new
        if diff < tol:
            break
    return pr, iters


def detect_communities(G: nx.DiGraph) -> dict:
    G_undir = G.to_undirected()
    if G_undir.number_of_nodes() == 0:
        return {}
    if G_undir.number_of_edges() == 0:
        return {n: 0 for n in G_undir.nodes()}
    try:
        comms = list(nx.community.louvain_communities(G_undir, seed=42))
    except Exception:
        comms = list(nx.community.greedy_modularity_communities(G_undir))
    comms.sort(key=len, reverse=True)
    node_map = {}
    for cid, members in enumerate(comms):
        for m in members:
            node_map[m] = cid
    return node_map


def get_page_name(url: str, page_titles: dict | None = None, max_len: int = 30) -> str:
    parsed = urlparse(url)
    if page_titles and url in page_titles:
        title = str(page_titles[url]).strip()
        for sep in [" - ", " | ", " — ", " :: ", " – "]:
            if sep in title:
                parts = title.split(sep)
                if len(parts[0]) > 3:
                    title = parts[0].strip()
        if title and title != "-" and title != url and not title.startswith(("http://", "https://")):
            if not any(err in title.lower() for err in ["not found", "error 404", "tidak ditemukan", "404 error", "access denied"]):
                return title[:max_len]

    netloc = parsed.netloc.replace("www.", "")
    path = parsed.path.strip("/")
    parts = netloc.split(".")
    subdomain = parts[0] if len(parts) > 2 else ""

    if path:
        slug_parts = [p for p in path.split("/") if p and not p.isdigit()]
        if slug_parts:
            last_slug = slug_parts[-1].replace(".html", "").replace(".htm", "").replace(".php", "")
            clean_slug = last_slug.replace("-", " ").replace("_", " ").title()
            if subdomain and subdomain != "www":
                return f"[{subdomain}] {clean_slug}"[:max_len]
            return clean_slug[:max_len]

    if subdomain and subdomain != "www":
        return f"[{subdomain}] Beranda"[:max_len]
    return f"Beranda ({netloc})"[:max_len]


class WebCrawler:
    def __init__(self, seed_url: str, max_pages: int = 25, delay: float = 0.35, timeout: int = 12, allowed_domains=None):
        self.seed_url = seed_url
        self.max_pages = max_pages
        self.delay = delay
        self.timeout = timeout
        parsed = urlparse(seed_url)
        self.seed_domain = parsed.netloc.replace("www.", "")
        self.allowed_domains = allowed_domains or [self.seed_domain]
        self.visited = set()
        self.edges = []
        self.page_titles = {}
        self.failed_urls = []

        self.session = requests.Session()
        retries = Retry(total=2, backoff_factor=0.25, status_forcelist=[500, 502, 503, 504])
        self.session.mount("https://", HTTPAdapter(max_retries=retries))
        self.session.mount("http://", HTTPAdapter(max_retries=retries))
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "id,en-US;q=0.9,en;q=0.8",
        }

    def _normalize_url(self, url: str) -> str:
        parsed = urlparse(url)
        path = parsed.path.rstrip("/")
        return f"{parsed.scheme}://{parsed.netloc}{path}"

    def _is_valid_url(self, url: str) -> bool:
        try:
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https"):
                return False
            if not any(d in parsed.netloc for d in self.allowed_domains):
                return False
            skip_ext = (
                ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".zip", ".rar",
                ".docx", ".xlsx", ".pptx", ".css", ".js", ".svg", ".mp4",
                ".mp3", ".ico", ".xml", ".rss", ".json", ".webp", ".woff", ".woff2",
            )
            if parsed.path.lower().endswith(skip_ext):
                return False
            if any(bad in parsed.path.lower() for bad in ["/wp-includes/", "/feed/", "/feed", "/trackback/"]):
                return False
            return True
        except Exception:
            return False

    def _fetch(self, url: str):
        try:
            return self.session.get(url, headers=self.headers, timeout=self.timeout, allow_redirects=True, verify=True)
        except requests.exceptions.SSLError:
            return self.session.get(url, headers=self.headers, timeout=self.timeout, allow_redirects=True, verify=False)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            if url.startswith("https://"):
                return self.session.get("http://" + url[8:], headers=self.headers, timeout=self.timeout, allow_redirects=True)
            raise

    def crawl(self):
        queue = deque([self._normalize_url(self.seed_url)])
        while queue and len(self.visited) < self.max_pages:
            current_url = queue.popleft()
            if current_url in self.visited:
                continue
            try:
                resp = self._fetch(current_url)
                if resp.status_code != 200 or "text/html" not in resp.headers.get("Content-Type", ""):
                    self.failed_urls.append((current_url, f"HTTP {resp.status_code}"))
                    continue

                soup = BeautifulSoup(resp.text, "html.parser")
                t_tag = soup.find("title")
                title = t_tag.get_text(strip=True) if t_tag else current_url
                if any(sig in title.lower() for sig in ["page not found", "404 not found", "404 error", "access denied"]):
                    self.failed_urls.append((current_url, f"Soft-404: {title}"))
                    continue

                self.visited.add(current_url)
                self.page_titles[current_url] = title

                found_links = set()
                for a_tag in soup.find_all("a", href=True):
                    full_url = urljoin(current_url, a_tag["href"].strip())
                    norm = self._normalize_url(full_url)
                    if self._is_valid_url(norm) and norm != current_url:
                        found_links.add(norm)

                for target in found_links:
                    self.edges.append((current_url, target))
                    if target not in self.visited:
                        queue.append(target)

                time.sleep(self.delay)
            except Exception as e:
                self.failed_urls.append((current_url, str(e)[:60]))
        return self.visited, self.edges, self.page_titles


def build_pagerank_payload(G: nx.DiGraph, titles: dict, seed_url: str, damping: float = 0.85, failed_count: int = 0) -> dict:
    pr_scores, iters = compute_pagerank_with_iter(G, alpha=damping)
    ranking = sorted(pr_scores.items(), key=lambda x: x[1], reverse=True)
    in_degs = dict(G.in_degree())
    out_degs = dict(G.out_degree())
    bet_scores = nx.betweenness_centrality(G) if G.number_of_nodes() > 2 else {n: 0.0 for n in G.nodes()}
    clusters = detect_communities(G)

    G_undir = G.to_undirected()
    clustering_coeff = nx.average_clustering(G_undir) if G_undir.number_of_nodes() > 1 else 0.0
    if G_undir.number_of_nodes() > 1:
        if nx.is_connected(G_undir):
            avg_path_len = nx.average_shortest_path_length(G_undir)
        else:
            largest_cc = max(nx.connected_components(G_undir), key=len)
            avg_path_len = nx.average_shortest_path_length(G_undir.subgraph(largest_cc)) if len(largest_cc) > 1 else 0.0
    else:
        avg_path_len = 0.0

    density_val = nx.density(G) if G.number_of_nodes() > 1 else 0.0
    max_pr = ranking[0][1] if ranking else 1.0
    min_pr = ranking[-1][1] if ranking else 0.0

    ranking_rows = []
    for idx, (url, score) in enumerate(ranking, start=1):
        cid = clusters.get(url, 0)
        ranking_rows.append({
            "rank": idx,
            "name": get_page_name(url, titles, max_len=36),
            "title_full": titles.get(url, url),
            "url": url,
            "pagerank": round(score, 6),
            "in_degree": int(in_degs.get(url, 0)),
            "out_degree": int(out_degs.get(url, 0)),
            "betweenness": round(float(bet_scores.get(url, 0.0)), 6),
            "cluster": cid + 1,
        })

    # Vis.js payload (palet tinta cetak industrial di atas kardus seperti NODECRAFT)
    top3_urls = {r["url"] for r in ranking_rows[:3]}
    top5_urls = {r["url"] for r in ranking_rows[:5]}
    top1_url = ranking_rows[0]["url"] if ranking_rows else seed_url

    vis_nodes = []
    for row in ranking_rows:
        url = row["url"]
        score = row["pagerank"]
        cid = row["cluster"] - 1
        norm_score = (score - min_pr) / (max_pr - min_pr) if max_pr > min_pr else 0.5
        # Gradasi kraft -> terracotta sesuai skor PageRank di NODECRAFT
        r_col = int(214 - norm_score * 120)
        g_col = int(188 - norm_score * 115)
        b_col = int(151 - norm_score * 110)
        pr_color = f"rgb({r_col},{g_col},{b_col})"

        is_anchor = (url == top1_url or url == seed_url)
        cluster_bg = "#1f1a16" if is_anchor else CLUSTER_COLORS[cid % len(CLUSTER_COLORS)]

        vis_nodes.append({
            "id": url,
            "label": row["name"],
            "title_full": row["title_full"],
            "url": url,
            "rank": row["rank"],
            "pagerank": score,
            "in_degree": row["in_degree"],
            "out_degree": row["out_degree"],
            "betweenness": row["betweenness"],
            "cluster": row["cluster"],
            "is_anchor": is_anchor,
            "is_top3": url in top3_urls,
            "is_top5": url in top5_urls,
            "base_size": round(14 + (norm_score ** 0.8) * 45, 2),
            "cluster_color": cluster_bg,
            "pr_color": "#1f1a16" if is_anchor else pr_color,
        })

    vis_edges = [
        {"from": u, "to": v, "is_highlight": v in top3_urls}
        for u, v in G.edges()
    ]

    top1 = ranking_rows[0] if ranking_rows else {"name": "-", "pagerank": 0.0, "url": "-"}
    return {
        "meta": {
            "seed_url": seed_url,
            "total_nodes": G.number_of_nodes(),
            "total_edges": G.number_of_edges(),
            "density": round(density_val, 4),
            "clustering_coeff": round(clustering_coeff, 4),
            "avg_path_len": round(avg_path_len, 2),
            "damping_factor": damping,
            "converged_at": iters,
            "failed_count": failed_count,
            "top1_name": top1["name"],
            "top1_pagerank": top1["pagerank"],
            "top1_url": top1["url"],
        },
        "ranking": ranking_rows,
        "top10": ranking_rows[:10],
        "graph": {
            "nodes": vis_nodes,
            "edges": vis_edges,
        },
    }


def load_pagerank_from_json(json_path: Path) -> dict:
    raw = json.loads(json_path.read_text(encoding="utf-8"))
    meta = raw.get("metadata", {})
    G = nx.DiGraph()
    titles = {}
    for n in raw.get("nodes", []):
        nid = n["id"]
        G.add_node(nid)
        titles[nid] = n.get("title", nid)
    for e in raw.get("edges", []):
        u, v = e.get("source"), e.get("target")
        if u in G and v in G and u != v:
            G.add_edge(u, v)

    payload = build_pagerank_payload(
        G,
        titles=titles,
        seed_url=meta.get("seed_url", "https://www.trunojoyo.ac.id"),
        damping=float(meta.get("damping_factor", 0.85)),
    )
    if meta.get("converged_at_iteration"):
        payload["meta"]["converged_at"] = meta["converged_at_iteration"]
    return payload


def crawl_and_compute_pagerank(seed_url: str, max_pages: int = 25, delay: float = 0.35, damping: float = 0.85, allowed_domains_raw: str = "") -> dict:
    raw_seed = seed_url.strip()
    if not raw_seed.startswith(("http://", "https://")):
        raw_seed = "https://" + raw_seed

    parsed = urlparse(raw_seed)
    seed_domain = parsed.netloc.replace("www.", "")
    allowed = [d.strip() for d in allowed_domains_raw.split(",") if d.strip()] if allowed_domains_raw.strip() else [seed_domain]

    crawler = WebCrawler(seed_url=raw_seed, max_pages=max_pages, delay=delay, timeout=12, allowed_domains=allowed)
    visited, edges, titles = crawler.crawl()
    if not visited:
        reason = crawler.failed_urls[0][1] if crawler.failed_urls else "Server tidak merespons."
        raise RuntimeError(f"Gagal melakukan crawling dari {raw_seed}: {reason}")

    G = nx.DiGraph()
    G.add_nodes_from(visited)
    G.add_edges_from((u, v) for u, v in edges if u in visited and v in visited)
    G.remove_edges_from(nx.selfloop_edges(G))
    return build_pagerank_payload(G, titles=titles, seed_url=raw_seed, damping=damping, failed_count=len(crawler.failed_urls))
