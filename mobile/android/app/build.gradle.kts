plugins {
    id("com.android.application")
    // The Flutter Gradle Plugin must be applied after the Android and Kotlin Gradle plugins.
    id("dev.flutter.flutter-gradle-plugin")
}

android {
    namespace = "in.carbonx.carbonx_mobile"
    compileSdk = flutter.compileSdkVersion
    ndkVersion = flutter.ndkVersion

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    defaultConfig {
        applicationId = "in.carbonx.carbonx_mobile"
        // You can update the following values to match your application needs.
        // For more information, see: https://flutter.dev/to/review-gradle-config.
        minSdk = flutter.minSdkVersion
        targetSdk = flutter.targetSdkVersion
        versionCode = flutter.versionCode
        versionName = flutter.versionName
    }

    val releaseKeyPath = System.getenv("CARBONX_KEYSTORE_PATH")
    val releaseStorePassword = System.getenv("CARBONX_KEYSTORE_PASSWORD")
    val releaseKeyAlias = System.getenv("CARBONX_KEY_ALIAS")
    val releaseKeyPassword = System.getenv("CARBONX_KEY_PASSWORD")
    val releaseSigningValues = listOf(
        releaseKeyPath,
        releaseStorePassword,
        releaseKeyAlias,
        releaseKeyPassword,
    )
    val hasReleaseSigningValues = releaseSigningValues.any { !it.isNullOrBlank() }
    val hasAllReleaseSigningValues = releaseSigningValues.all { !it.isNullOrBlank() }
    val releaseKeystoreExists = releaseKeyPath?.let { file(it).isFile } == true

    if (hasReleaseSigningValues && (!hasAllReleaseSigningValues || !releaseKeystoreExists)) {
        throw GradleException(
            "Release signing requires all CARBONX_KEYSTORE_* variables and an existing keystore file."
        )
    }

    if (hasAllReleaseSigningValues && releaseKeystoreExists) {
        signingConfigs.create("carbonxRelease") {
            storeFile = file(releaseKeyPath!!)
            storePassword = releaseStorePassword
            keyAlias = releaseKeyAlias
            keyPassword = releaseKeyPassword
        }
    }

    buildTypes {
        release {
            signingConfig = if (hasAllReleaseSigningValues && releaseKeystoreExists) {
                signingConfigs.getByName("carbonxRelease")
            } else {
                signingConfigs.getByName("debug")
            }
        }
    }
}

kotlin {
    compilerOptions {
        jvmTarget = org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17
    }
}

flutter {
    source = "../.."
}
