plugins {
    id("com.android.application")
}

android {
    namespace = "io.github.dadanny1122.videohelper"
    compileSdk = 37
    compileSdkMinor = 2   // GeckoView 162 要 37.2

    defaultConfig {
        applicationId = "io.github.dadanny1122.videohelper"
        minSdk = 26          // GeckoView 最低 Android 8.0
        targetSdk = 36
        versionCode = 1
        versionName = "0.1.0-poc"
        ndk { abiFilters += "arm64-v8a" }   // Pixel 只要 arm64，不打 universal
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

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.getByName("debug")   // PoC：只給自己測，正式版改用 Secrets 的金鑰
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
}
