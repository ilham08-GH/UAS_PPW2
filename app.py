"""
app.py
Aplikasi Web Flask: Analisis Referensi, Jaringan Sitasi & Kositasi
"""

import io
import os
from pathlib import Path

import pandas as pd
from flask import Flask, Response, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

from bibliometric_engine import run_bibliometric_pipeline

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DEFAULT_REF_CSV = DATA_DIR / "referensi_per_paper.csv"
DEFAULT_CRAWL_CSV = DATA_DIR / "hasil_gabungan.csv"
CACHE_DIR = DATA_DIR / "cache_graf"
UPLOAD_DIR = DATA_DIR / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024

CURRENT_STATE = {
    "data": None,
}


def load_default_analysis():
    src = DEFAULT_REF_CSV if DEFAULT_REF_CSV.exists() else DEFAULT_CRAWL_CSV
    CURRENT_STATE["data"] = run_bibliometric_pipeline(
        csv_path=src,
        cache_dir=CACHE_DIR,
        metadata_csv_path=DEFAULT_CRAWL_CSV,
    )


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
        return redirect(url_for("index", error="Harap unggah file .csv hasil crawling (memiliki kolom doi/title)."))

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


@app.route("/health", methods=["GET"])
def health():
    return {"status": "ok", "service": "slr-bibliometrik-graf"}


if __name__ == "__main__":
    load_default_analysis()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
