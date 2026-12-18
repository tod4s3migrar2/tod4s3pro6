plugins {
    id("com.android.application")
}

val adminKeystore = System.getenv("ADMIN_KEYSTORE_PATH")
val adminStorePassword = System.getenv("ADMIN_STORE_PASSWORD")
val adminKeyAlias = System.getenv("ADMIN_KEY_ALIAS")
val adminKeyPassword = System.getenv("ADMIN_KEY_PASSWORD")

android {
    namespace = "com.tod4s3.admin"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.tod4s3.admin"
        minSdk = 24
        targetSdk = 35
        versionCode = 1
        versionName = "1.0"
    }

    if (!adminKeystore.isNullOrBlank() && !adminStorePassword.isNullOrBlank()
        && !adminKeyAlias.isNullOrBlank() && !adminKeyPassword.isNullOrBlank()) {
        signingConfigs {
            create("adminRelease") {
                storeFile = file(adminKeystore)
                storePassword = adminStorePassword
                keyAlias = adminKeyAlias
                keyPassword = adminKeyPassword
            }
        }
    }

    buildTypes {
        getByName("release") {
            isMinifyEnabled = false
            if (!adminKeystore.isNullOrBlank() && !adminStorePassword.isNullOrBlank()
                && !adminKeyAlias.isNullOrBlank() && !adminKeyPassword.isNullOrBlank()) {
                signingConfig = signingConfigs.getByName("adminRelease")
            }
        }
    }
}

dependencies {
    implementation("androidx.activity:activity:1.10.1")
}
