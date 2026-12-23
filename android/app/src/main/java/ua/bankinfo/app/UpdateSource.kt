package ua.bankinfo.app

/** Откуда AppUpdate.kt берёт выпуски: $REPO/releases/download/$TAG<версия>/$APK-<версия>.apk (рядом .sha256 и .txt). */
object UpdateSource {
    const val REPO = "https://github.com/testbox017-lab/BankInfo_bot"
    const val TAG = "app-v"
    const val APK = "bankinfo"
}
