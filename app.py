"""
app.py
Aplikasi Web Multi-Page (1 Port) untuk UAS PPW:
- Halaman 1 (/): Analisis Referensi, Jaringan Sitasi & Ko-Sitasi Jurnal (SLR)
- Halaman 2 (/pagerank): Web Structure Mining — Crawling Link, Citation Graph & PageRank
"""

import io
import os
from pathlib import Path

import pandas as pd
from flask import Flask, Response, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

from bibliometric_engine import run_bibliometric_pipeline
from pagerank_engine import crawl_and_compute_pagerank, load_pagerank_from_json

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_REF_CSV = DATA_DIR / "referensi_per_paper.csv"
DEFAULT_CRAWL_CSV = DATA_DIR / "hasil_gabungan.csv"
DEFAULT_PR_JSON = DATA_DIR / "graph_pagerank.json"
CACHE_DIR = DATA_DIR / "cache_graf"
UPLOAD_DIR = DATA_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

CURRENT_STATE = {
    "data": None,
    "pagerank": None,
}


def load_default_analysis():
    src = DEFAULT_REF_CSV if DEFAULT_REF_CSV.exists() else DEFAULT_CRAWL_CSV
    CURRENT_STATE["data"] = run_bibliometric_pipeline(
        csv_path=src,
        cache_dir=CACHE_DIR,
        metadata_csv_path=DEFAULT_CRAWL_CSV,
    )


def load_default_pagerank():
    if DEFAULT_PR_JSON.exists():
        CURRENT_STATE["pagerank"] = load_pagerank_from_json(DEFAULT_PR_JSON)


# =============================================================================
# HALAMAN 1: ANALISIS KOSITASI & BIBLIOMETRIK SLR (/)
# =============================================================================
@app.route("/", methods=["GET"])
def index():
    if CURRENT_STATE["data"] is None:
        load_default_analysis()
    return render_template(
        "index.html",
        r=CURRENT_STATE["data"],
        error_msg=request.args.get("error", ""),
    )


@app.route("/upload-csv", methods=["POST"])
def upload_csv():
    file = request.files.get("csv_file")
    if not file or not file.filename.lower().endswith(".csv"):
        return redirect(url_for("index", error="Harap unggah file .csv hasil crawling atau referensi_per_paper.csv."))

    safe_name = secure_filename(file.filename)
    tmp_path = UPLOAD_DIR / safe_name
    file.save(tmp_path)

    try:
        CURRENT_STATE["data"] = run_bibliometric_pipeline(
            csv_path=tmp_path,
            cache_dir=CACHE_DIR,
            metadata_csv_path=DEFAULT_CRAWL_CSV,
        )
        return redirect(url_for("index"))
    except Exception as e:
        return redirect(url_for("index", error=f"Gagal memproses CSV: {e}"))


@app.route("/reset", methods=["POST"])
def reset():
    load_default_analysis()
    return redirect(url_for("index"))


@app.route("/export/kositasi", methods=["GET"])
def export_kositasi():
    if CURRENT_STATE["data"] is None:
        load_default_analysis()
    rows = [
        {
            "Referensi_A": p["ref1_label"],
            "Judul_A": p["ref1_title"],
            "Referensi_B": p["ref2_label"],
            "Judul_B": p["ref2_title"],
            "Kositasi": p["kositasi"],
            "Cosine": p["cosine"],
        }
        for p in CURRENT_STATE["data"]["table_cocit_pairs"]
    ]
    buf = io.StringIO()
    pd.DataFrame(rows).to_csv(buf, index=False)
    return Response(
        ("\ufeff" + buf.getvalue()).encode("utf-8"),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=pasangan_kositasi.csv"},
    )


@app.route("/export/referensi_per_paper", methods=["GET"])
def export_referensi_per_paper():
    if CURRENT_STATE["data"] is None:
        load_default_analysis()
    rows = CURRENT_STATE["data"]["referensi_per_paper"]
    buf = io.StringIO()
    pd.DataFrame(rows).to_csv(buf, index=False)
    return Response(
        ("\ufeff" + buf.getvalue()).encode("utf-8"),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=referensi_per_paper.csv"},
    )


# =============================================================================
# HALAMAN 2: WEB CRAWLING & PAGERANK (/pagerank)
# =============================================================================
@app.route("/pagerank", methods=["GET"])
def pagerank_page():
    if CURRENT_STATE["pagerank"] is None:
        load_default_pagerank()
    return render_template(
        "pagerank.html",
        pr=CURRENT_STATE["pagerank"],
        error_msg=request.args.get("error", ""),
        success_msg=request.args.get("success", ""),
    )


@app.route("/pagerank/crawl", methods=["POST"])
def pagerank_crawl():
    seed_url = (request.form.get("seed_url") or "").strip()
    if not seed_url:
        return redirect(url_for("pagerank_page", error="Masukkan Seed URL terlebih dahulu."))

    allowed_domains = request.form.get("allowed_domains") or ""
    max_pages = max(5, min(60, int(request.form.get("max_pages") or 20)))
    delay = max(0.1, min(2.0, float(request.form.get("delay") or 0.35)))
    damping = max(0.10, min(0.99, float(request.form.get("damping") or 0.85)))

    try:
        CURRENT_STATE["pagerank"] = crawl_and_compute_pagerank(
            seed_url=seed_url,
            max_pages=max_pages,
            delay=delay,
            damping=damping,
            allowed_domains_raw=allowed_domains,
        )
        total = CURRENT_STATE["pagerank"]["meta"]["total_nodes"]
        return redirect(url_for("pagerank_page", success=f"Crawling selesai: {total} halaman berhasil dipetakan."))
    except Exception as e:
        return redirect(url_for("pagerank_page", error=str(e)))


@app.route("/pagerank/reset", methods=["POST"])
def pagerank_reset():
    load_default_pagerank()
    return redirect(url_for("pagerank_page", success="Kembali ke dataset bawaan trunojoyo.ac.id."))


@app.route("/export/pagerank", methods=["GET"])
def export_pagerank():
    if CURRENT_STATE["pagerank"] is None:
        load_default_pagerank()
    rows = [
        {
            "Rank": r["rank"],
            "Judul_Halaman": r["name"],
            "URL": r["url"],
            "PageRank": r["pagerank"],
            "In_Degree": r["in_degree"],
            "Out_Degree": r["out_degree"],
            "Betweenness": r["betweenness"],
            "Klaster": r["cluster"],
        }
        for r in CURRENT_STATE["pagerank"]["ranking"]
    ]
    buf = io.StringIO()
    pd.DataFrame(rows).to_csv(buf, index=False)
    return Response(
        ("\ufeff" + buf.getvalue()).encode("utf-8"),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=top_pagerank.csv"},
    )


@app.route("/health", methods=["GET"])
def health():
    return {"status": "ok", "service": "uas-ppw-multipage"}


if __name__ == "__main__":
    load_default_analysis()
    load_default_pagerank()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
