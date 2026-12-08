// AGP 9 內建 Kotlin（不用另外套 org.jetbrains.kotlin.android）；GeckoView 162 要 compileSdk 37.2 → AGP 9.2
// GeckoView 162 用 Kotlin 2.4 編譯 → 把 Kotlin 外掛升到同一版（AGP 會用 classpath 上比較新的那個）
buildscript {
    repositories { google(); mavenCentral() }
    dependencies { classpath("org.jetbrains.kotlin:kotlin-gradle-plugin:2.4.21") }
}
plugins {
    id("com.android.application") version "9.2.1" apply false
}
