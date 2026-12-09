# Sensor Longsor untuk Android

APK ini membuka dasbor warga Tencent saat aplikasi dijalankan. Teknisi masuk melalui tombol **Masuk teknisi** untuk melihat grafik dan mengelola ambang. Semua status berasal dari maket simulasi.

[Unduh APK siap pasang dari GitHub Releases](https://github.com/vq9tgb9t/Dashboard-Deteksi-Tanah-Longsor/releases/latest/download/SensorLongsor-Rust.apk). Untuk memakai aplikasi, cukup sambungkan HP ke internet.

## Implementasi Android dan Rust

[Pustaka Rust](rust/src/lib.rs) menentukan alamat awal, membatasi navigasi ke origin HTTPS proyek, dan menentukan navigasi kembali di riwayat login teknisi. Activity Java menghubungkan pustaka tersebut ke Android System WebView melalui JNI. Sesi, grafik, halaman warga, dan pengaturan ambang berasal dari dasbor Tencent. [JNI Android](https://developer.android.com/ndk/guides/jni-tips) · [WebView Android](https://developer.android.com/develop/ui/views/layout/webapps/webview)

APK versi 1.1 memuat pustaka native untuk ARM64, ARM 32-bit, dan x86-64. APK 1.1 memakai ID aplikasi dan kunci penandatanganan yang sama dengan versi sebelumnya agar dapat dipasang sebagai pembaruan.

## Pasang dan uji di HP

1. Salin `dist/SensorLongsor-Rust.apk` ke HP Android 7.0 atau lebih baru. Pastikan Android System WebView atau Chrome diperbarui agar bisa menjalankan fitur web modern yang digunakan portal.
2. Buka berkas APK. Jika Android meminta izin **Instal aplikasi tidak dikenal**, izinkan untuk aplikasi yang membuka berkas itu. Izin dapat dimatikan kembali setelah pemasangan.
3. Jalankan **Sensor Longsor** dengan data seluler. Halaman pertama adalah **Dasbor warga**. Cocokkan waktu sampel dengan dasbor di browser. Saat ESP32 berhenti mengirim, periksa keterangan pemantauan dan waktu terakhir.
4. Ketuk **Masuk teknisi**, masuk dengan akun proyek, lalu buka grafik dan menu **Ambang**. Untuk menguji tampilan saja, cukup baca nilai saat ini. Jika menyimpan perubahan di menu itu, ESP32 yang aktif dapat menerapkan nilai baru.
5. Buka tampilan **Warga** dari portal teknisi, gunakan tombol Kembali Android, lalu ketuk **Keluar**. Pastikan membuka menu teknisi lagi meminta login.
6. Tutup aplikasi. Aktifkan mode pesawat, buka kembali aplikasi, lalu pulihkan koneksi dan ketuk **Coba lagi** jika halaman gagal dimuat. Pastikan waktu telemetri kembali maju sewaktu ESP32 online.

Peringatan di versi ini tampil selama dasbor terbuka. Riwayat tersimpan di Tencent dan dapat dibaca lagi saat aplikasi dibuka. Notifikasi Android ketika aplikasi ditutup memerlukan pengiriman push tersendiri.

## Bangun ulang APK

Pada Linux x86-64, siapkan JDK 17, Android SDK Platform 36, Android SDK Build-Tools 36.0.0, Android NDK 28.2, serta Rust dan Cargo. Skrip mencari NDK di SDK atau melalui `ANDROID_NDK_HOME`. Dari direktori utama proyek jalankan:

```sh
rustup target add aarch64-linux-android armv7-linux-androideabi x86_64-linux-android
bash android-dashboard/build.sh
```

Hasil ada di `android-dashboard/dist/SensorLongsor-Rust.apk`. Skrip memakai kunci debug Android milik pengguna untuk pemasangan langsung, memeriksa penempatan pustaka native, dan memverifikasi tanda tangan. Untuk memperbarui aplikasi yang sudah dipasang, gunakan kunci yang sama. APK distribusi resmi memerlukan kunci rilis yang dikelola pemilik proyek.
