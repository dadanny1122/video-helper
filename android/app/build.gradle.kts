plugins {
    id("com.android.application")
}

android {
    namespace = "io.github.dadanny1122.videohelper"
    compileSdk = 37
    compileSdkMinor = 2   // GeckoView 162 要 37.2

    defaultConfig {
        applicationId = "io.github.dadanny1122.videohelper"
        minSdk = 29          // P2-5b：存檔用 MediaStore.Downloads／IS_PENDING 要 Android 10（GeckoView 本身最低 8.0）
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0-poc"
        // Pixel 只要 arm64，不打 universal；P2-8 模擬器 CI 傳 -PvhAbi=x86_64（配 -PgeckoviewArtifact=geckoview-x86_64）
        ndk { abiFilters += (providers.gradleProperty("vhAbi").orNull ?: "arm64-v8a") }
    }

    // 兩個引擎各一個 APK：可以同時裝在 Pixel 上比較（D2、D4）
    flavorDimensions += "engine"
    productFlavors {
        create("gecko") { dimension = "engine" }
        create("webview") {
            dimension = "engine"
            applicationIdSuffix = ".webview"
        }
    }

    // PoC 測試簽章：CI 產生一把固定的金鑰（存在 Actions 快取，不進 git），每次打包簽章一樣 → 手機可以直接覆蓋更新
    // 正式版另外用 GitHub Secrets 的金鑰（Go 之後才做）
    signingConfigs {
        create("poc") {
            storeFile = file(System.getenv("VH_POC_KEYSTORE") ?: "${System.getProperty("user.home")}/.android/debug.keystore")
            storePassword = "android"; keyAlias = "androiddebugkey"; keyPassword = "android"
        }
    }

    buildTypes {
        // P3-0 驗證（不合併）：-Pp3spike=true 打的 debug 版換套件名稱，可以跟 Pixel 上的正式 App 同時安裝、不動到它的設定
        getByName("debug") {
            if (providers.gradleProperty("p3spike").orNull == "true") { applicationIdSuffix = ".p3"; versionNameSuffix = "-p3spike" }
        }
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.getByName(if (System.getenv("VH_POC_KEYSTORE") != null) "poc" else "debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { buildConfig = true }
    // 原生程式庫壓縮存放：APK 檔案小很多（GeckoView 的 libxul.so 很大），代價是安裝時要解壓一次
    // P0 實測：不壓縮＝檔案 190 MB／下載 89 MB；壓縮的數字見 CI
    packaging { jniLibs { useLegacyPackaging = true } }
}

val geckoArtifact = providers.gradleProperty("geckoviewArtifact").get()
val geckoVersion = providers.gradleProperty("geckoviewVersion").get()

dependencies {
    "geckoImplementation"("org.mozilla.geckoview:$geckoArtifact:$geckoVersion")
    "webviewImplementation"("androidx.webkit:webkit:1.14.0")
    // P3-0 驗證（只在 debug）：App 自己下載用 OkHttp（D5 已同意；正式版在 P3-2 才加、版本鎖進 components.lock）
    "debugImplementation"("com.squareup.okhttp3:okhttp:4.12.0")   // AGP 9 的 geckoDebugImplementation 在這時還不存在 → 用 debugImplementation（release 不受影響）
    // P2-5a：純 Kotlin 的 JUnit 測試（UrlGuard）；android.jar 的 org.json 只是空殼，測試要真的實作
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250517")
}
