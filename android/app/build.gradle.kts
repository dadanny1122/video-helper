plugins {
    id("com.android.application")
}

// P5-2：版本只寫在 gradle.properties；版本碼＝major*10000＋minor*100＋patch（跟 .github/android_release.py 同一條規則）
val vhVersion = providers.gradleProperty("vhVersionName").get()
val vhVersionCode = vhVersion.split(".").map { it.toInt() }.let { (a, b, c) ->
    require(b < 100 && c < 100) { "版本第二、三段不能超過 99：$vhVersion" }
    a * 10000 + b * 100 + c
}
// 正式版：只有 android-release.yml 和 CI 的發布演練會傳 -PvhOfficial=true；這裡不簽章，簽章在另一個 job 做
val vhOfficial = providers.gradleProperty("vhOfficial").orNull == "true"

android {
    namespace = "io.github.dadanny1122.videohelper"
    compileSdk = 37
    compileSdkMinor = 2   // GeckoView 162 要 37.2

    defaultConfig {
        applicationId = "io.github.dadanny1122.videohelper"
        minSdk = 29          // P2-5b：存檔用 MediaStore.Downloads／IS_PENDING 要 Android 10（GeckoView 本身最低 8.0）
        targetSdk = 36
        versionCode = vhVersionCode
        versionName = vhVersion
        manifestPlaceholders["vhLabel"] = "@string/app_name"
        buildConfigField("String", "GECKOVIEW", "\"${providers.gradleProperty("geckoviewVersion").get()}\"")
        // Pixel 只要 arm64，不打 universal；P2-8 模擬器 CI 傳 -PvhAbi=x86_64（配 -PgeckoviewArtifact=geckoview-x86_64）
        ndk { abiFilters += (providers.gradleProperty("vhAbi").orNull ?: "arm64-v8a") }
    }

    // 只剩 GeckoView（P5-1 拿掉 WebView 對照版）；flavor 留著，資料夾和工作名稱（assembleGeckoRelease）不用全部改名
    flavorDimensions += "engine"
    productFlavors {
        create("gecko") { dimension = "engine" }
    }

    // 測試簽章：CI 產生一把固定的金鑰（存在 Actions 快取，不進 git），每次打包簽章一樣 → 測試版可以直接覆蓋更新
    // 正式版的金鑰只在 android-release.yml 的 sign job 用，Gradle 碰不到
    signingConfigs {
        create("poc") {
            storeFile = file(System.getenv("VH_POC_KEYSTORE") ?: "${System.getProperty("user.home")}/.android/debug.keystore")
            storePassword = "android"; keyAlias = "androiddebugkey"; keyPassword = "android"
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            if (vhOfficial) {
                signingConfig = null
            } else {
                // PR 的測試版換一個套件名和名稱：可以跟正式版同時裝在手機上，測試不會動到正式版的資料
                applicationIdSuffix = ".dev"
                versionNameSuffix = "-dev"
                manifestPlaceholders["vhLabel"] = "Video Helper 測試版"
                signingConfig = signingConfigs.getByName(if (System.getenv("VH_POC_KEYSTORE") != null) "poc" else "debug")
            }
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
    // P3-2a：App 自己下載（NetFetcher）。strictly＝寫死版本；檔案指紋在 android/deps.lock.json，CI 核對
    "geckoImplementation"("com.squareup.okhttp3:okhttp") { version { strictly("4.12.0") } }
    "geckoImplementation"("com.squareup.okio:okio") { version { strictly("3.6.0") } }
    // P5-4：GeckoView 帶進來的 guava 33.3.1 有 CVE-2026-102554，至少用修好的版本；GeckoView 自己升到更新的就用它的
    constraints {
        "geckoImplementation"("com.google.guava:guava:33.7.2-android") { because("CVE-2026-102554") }
    }
    "testGeckoImplementation"("com.squareup.okhttp3:mockwebserver:4.12.0")
    "testGeckoImplementation"("com.squareup.okhttp3:okhttp-tls:4.12.0")
    // P2-5a：純 Kotlin 的 JUnit 測試（UrlGuard）；android.jar 的 org.json 只是空殼，測試要真的實作
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250517")
}
