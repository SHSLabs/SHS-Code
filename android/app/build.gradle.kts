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
        versionCode = 2
        versionName = "4.5.0-android.2"
        ndk { abiFilters += "arm64-v8a" }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
    }
    buildFeatures { compose = true }
    sourceSets["main"].apply {
        assets.srcDir("../generated/assets")
        jniLibs.srcDir("../generated/jniLibs")
    }
    androidResources { noCompress += "shs" }
    packaging.dex.useLegacyPackaging = true // Compress DEX for sideloading.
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
    implementation("androidx.compose.material:material-icons-core:1.7.8")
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

val packCore = tasks.register<Exec>("packCore") {
    val runtimeUrl = providers.gradleProperty("androidRuntimeBaseUrl")
        .orElse(providers.environmentVariable("SHS_ANDROID_RUNTIME_URL")).orElse("")
    inputs.property("androidRuntimeBaseUrl", runtimeUrl)
    environment("SHS_ANDROID_RUNTIME_URL", runtimeUrl.get())
    workingDir(rootDir)
    commandLine("python3", "runtime/pack.py", "core")
    inputs.files(fileTree("../../app") { exclude("**/__pycache__/**") }, fileTree("../runtime") {
        include("base.py", "pack.py", "bridge.py", "gateway.py", "NOTICES.md", "requirements.lock", "debian.json")
    })
    inputs.files(fileTree("../..") {
        include("providers/**", "docs/**", "src/**", "tests/**", "*.py", "*.toml", "LICENSE", "NOTICE", "README.md",
            "scripts/**", "desktop/**", "Dockerfile", "docker-compose.yml", "requirements.txt")
        exclude("**/__pycache__/**")
    })
    inputs.file("../generated/payload/linux.shs")
    inputs.file("src/main/assets/connections.json")
    inputs.dir("../generated/jniLibs/arm64-v8a")
    outputs.files("../generated/assets/core.shs", "../generated/assets/runtime.json")
}
tasks.matching { (it.name.startsWith("merge") && it.name.endsWith("Assets")) || it.name == "testDebugUnitTest" }.configureEach {
    dependsOn(packCore)
}
