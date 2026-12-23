// Video Helper Android PoC（docs/mobile/01-Android架構評估報告.md）
pluginManagement {
    repositories { google(); mavenCentral(); gradlePluginPortal() }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
        // GeckoView 只准從 Mozilla 抓：不會先去 Maven Central 問（白白遇到 429），也不會抓到別人放的同名套件
        exclusiveContent {
            forRepository { maven("https://maven.mozilla.org/maven2/") }
            filter { includeGroup("org.mozilla.geckoview") }
        }
    }
}
rootProject.name = "VideoHelperAndroid"
include(":app")
