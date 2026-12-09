# Sensor Longsor untuk Android

Sensor Longsor menampilkan status, grafik, dan riwayat peringatan dari maket simulasi. Aplikasi langsung membuka dasbor warga melalui internet. Warga bisa melihat status tanpa akun.

**[Unduh APK siap pasang](https://github.com/vq9tgb9t/Dashboard-Deteksi-Tanah-Longsor/releases/latest/download/SensorLongsor-Rust.apk)**

## Instalasi

1. Di HP Android, unduh **SensorLongsor-Rust.apk** lewat tautan di atas.
2. Buka berkas hasil unduhan dan ketuk **Pasang**. Jika Android meminta izin **Instal aplikasi tidak dikenal**, izinkan untuk aplikasi yang membuka APK, lalu lanjutkan pemasangan. Izin itu dapat dimatikan kembali setelah selesai.
3. Buka **Sensor Longsor**. Dasbor warga langsung tampil melalui Wi-Fi atau data seluler. Alamat dasbor sudah tersimpan di aplikasi.

Aplikasi mendukung Android 7.0 ke atas, termasuk Android 8 dan 8.1. Pada HP dengan WebView lama, aplikasi dapat meminta pembaruan **Android System WebView** atau **Google Chrome**. Uji pemasangan dan alur pemakaian dilakukan pada emulator Android 15.

## Penggunaan

- **Warga** dapat melihat status maket, waktu sampel terakhir, dan riwayat Bahaya langsung dari halaman awal.
- **Teknisi** dapat mengetuk **Masuk teknisi** dan memakai akun proyek untuk melihat grafik dan mengatur ambang. Setelah menyimpan perubahan, tunggu keterangan **Diterapkan oleh ESP32**. Ketuk **Keluar** saat selesai.
- Jika halaman gagal dimuat, periksa internet HP dan ketuk **Coba lagi**. Jika dasbor bisa dibuka tetapi menampilkan **Pemantauan terhenti**, periksa waktu sampel terakhir. Status itu berarti data baru dari maket belum diterima.

Semua status adalah simulasi maket. Peringatan terlihat di dasbor saat aplikasi terbuka.

## Source Android

Source aplikasi ada di [android-dashboard](android-dashboard/). Panduan build untuk pengembang tersimpan di [panduan Android](android-dashboard/README.md).
