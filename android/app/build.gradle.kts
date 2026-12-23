plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

// Версия приходит из CI: -PappVersion=1.2.3 (тег app-v1.2.3). Локально 0.0.1.
val appVersion: String = (findProperty("appVersion") as String?)?.takeIf { it.isNotBlank() } ?: "0.0.1"
val appVersionCode: Int = appVersion.split(".").map { it.toIntOrNull() ?: 0 }
    .let { (it + listOf(0, 0, 0)).take(3) }
    .let { (major, minor, patch) -> major * 10000 + minor * 100 + patch }
    .coerceAtLeast(1)

// Push (Firebase): значения из google-services.json, CI передаёт их -PfcmAppId=… (.github/scripts/fcm-args.sh).
// Без них приложение собирается и работает, только без push.
fun prop(name: String): String = (findProperty(name) as String?)?.trim() ?: ""

android {
    namespace = "ua.bankinfo.app"
    compileSdk = 37      // okhttp 5.5 требует компиляцию под API 37; targetSdk остаётся 36

    defaultConfig {
        applicationId = "ua.bankinfo.app"
        minSdk = 33          // Android 13+: новее API 33 только с проверкой SDK_INT
        targetSdk = 36
        versionCode = appVersionCode
        versionName = appVersion
        // Сборка одна, через Tailscale Funnel. Поле нужно AppUpdate.kt: он общий с приложениями других ботов,
        // где FUNNEL=true означает отдельный канал выпусков funnel-latest. Здесь выпуски обычные, app-v*.
        buildConfigField("boolean", "FUNNEL", "false")
        buildConfigField("String", "FCM_APP_ID", "\"${prop("fcmAppId")}\"")
        buildConfigField("String", "FCM_API_KEY", "\"${prop("fcmApiKey")}\"")
        buildConfigField("String", "FCM_PROJECT_ID", "\"${prop("fcmProjectId")}\"")
        buildConfigField("String", "FCM_SENDER_ID", "\"${prop("fcmSenderId")}\"")
    }

    // Ключ подписи из секретов GitHub (workflow кладёт файл и пароли в переменные окружения).
    val ksFile = System.getenv("ANDROID_KEYSTORE_FILE")
    signingConfigs {
        if (ksFile != null) {
            create("release") {
                storeFile = file(ksFile)
                storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("ANDROID_KEY_ALIAS")
                keyPassword = System.getenv("ANDROID_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            if (ksFile != null) signingConfig = signingConfigs.getByName("release")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    // lint на PR: код не зовёт API новее minSdk, и все строки переведены
    lint {
        checkOnly += setOf("NewApi", "MissingTranslation", "ExtraTranslation", "StringFormatMatches")
        abortOnError = true
        checkReleaseBuilds = false
    }

    // OkHttp в тестах на JVM зовёт android.util.Log, без этого падает
    testOptions { unitTests.isReturnDefaultValues = true }

    buildFeatures {
        compose = true
        buildConfig = true
    }
}

dependencies {
    val composeBom = platform("androidx.compose:compose-bom:2025.12.00")
    implementation(composeBom)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.activity:activity-compose:1.12.1")
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.10.0")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.11.0")
    implementation("com.squareup.okhttp3:okhttp:5.5.1")
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    implementation("com.google.zxing:core:3.4.1")   // та же версия, что у zxing-embedded: QR с картинки (QrImage)
    implementation("com.google.firebase:firebase-messaging:26.0.3")

    testImplementation("junit:junit:4.13.2")
    testImplementation("com.squareup.okhttp3:mockwebserver3:5.5.1")
    testImplementation("org.json:json:20250517")     // на телефоне org.json есть в Android, в тестах заглушка
}
