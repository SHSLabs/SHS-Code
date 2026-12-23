plugins {
    id("com.android.application") version "9.3.3"
    id("org.jetbrains.kotlin.plugin.compose") version "2.4.10"
}

android {
    namespace = "org.shslab.shscode"
    compileSdk = 37
    defaultConfig {
        applicationId = "org.shslab.shscode"
        minSdk = 30
        // Android's target-29 W^X rule prevents execution of extracted Linux
        // programs. This is a sideloaded development build, like Termux.
        targetSdk = 28
        versionCode = 1
        versionName = "4.4.0-android.1"
        ndk { abiFilters += "arm64-v8a" }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    buildFeatures { compose = true }
    sourceSets["main"].apply {
        assets.srcDir("../generated/assets")
        jniLibs.srcDir("../generated/jniLibs")
    }
    androidResources { noCompress += "shs" }
    packaging.jniLibs {
        useLegacyPackaging = true
        keepDebugSymbols += "**/lib*.so"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2026.09.00"))
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended:1.7.8")
    implementation("androidx.activity:activity-compose:1.13.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.11.1")
    implementation("androidx.documentfile:documentfile:1.1.0")
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20260814")
    androidTestImplementation(platform("androidx.compose:compose-bom:2026.09.00"))
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
    androidTestImplementation("androidx.test:runner:1.7.0")
}

val packCore by tasks.registering(Exec::class) {
    workingDir(rootDir)
    commandLine("python3", "runtime/pack.py", "core")
    inputs.files(fileTree("../../app") { exclude("**/__pycache__/**") }, fileTree("../runtime"))
    inputs.files(fileTree("../../providers"), fileTree("../..") { include("*.py", "*.toml", "LICENSE") })
    inputs.file("../generated/assets/linux.shs")
    inputs.dir("../generated/jniLibs/arm64-v8a")
    outputs.files("../generated/assets/core.shs", "../generated/assets/runtime.json")
}
tasks.matching { it.name.startsWith("merge") && it.name.endsWith("Assets") }.configureEach {
    dependsOn(packCore)
}
