# Analisis Bibliometrik Berbasis Graf & Ko-Sitasi Jurnal (SLR)

Proyek Web App untuk mengekstrak referensi jurnal ilmiah, membangun **Graf Hubungan Paper-dengan-Paper (*Bibliographic Coupling*)**, serta melakukan **Analisis Ko-Sitasi** guna menentukan **jurnal dan artikel referensi dengan ko-sitasi tertinggi**.

## Biodata Mahasiswa
- **Nama**: Muhammad Ilham Adila Almafaz
- **NIM**: 230411100113

## Fitur Utama
1. **Ekstraksi Referensi Otomatis**:
   - Dari metadata hasil crawl Scopus/WoS (`hasil_gabungan.csv`) via OpenAlex API + cache lokal.
   - Ekstraksi langsung bagian *References* dari file PDF jurnal menggunakan `pypdf`.
2. **Graf Hubungan Paper-dengan-Paper**:
   - Memetakan keterkaitan antar-paper berdasarkan referensi bersama (*Bibliographic Coupling*), skor Jaccard Similarity, dan PageRank.
3. **Analisis Ko-Sitasi (Artikel & Jurnal)**:
   - Menghitung dan meranking **Jurnal/Publikasi dengan ko-sitasi paling tinggi** dan **Artikel Referensi Fondasional** beserta deteksi klaster dan metrik graf (*PageRank*, *Betweenness Centrality*, *Weighted Degree*).
4. **Satu Halaman Dashboard Interaktif**:
   - Kedua graf interaktif (Vis.js) tampil berdampingan dalam satu halaman, mendukung klik simpul/edge, unggah CSV/PDF baru, dan ekspor CSV.

## Cara Menjalankan dengan Docker Compose

1. Buka `docker-compose.yml` dan sesuaikan port sebelah kiri (`9001`) dengan nomor urut mahasiswa (misal `9001`, `9002`, `9003`, dst.):
   ```yaml
   ports:
     - "9001:5000"
   ```
2. Build & jalankan container:
   ```bash
   docker compose up -d --build
   ```
3. Akses di browser:
   ```text
   http://localhost:9001
   ```
