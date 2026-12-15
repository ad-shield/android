import com.android.tools.r8.CompilationFailedException
import com.android.tools.r8.CompilationMode
import com.android.tools.r8.Diagnostic
import com.android.tools.r8.DiagnosticsHandler
import com.android.tools.r8.OutputMode
import com.android.tools.r8.R8
import com.android.tools.r8.R8Command
import com.android.tools.r8.origin.Origin
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.jar.JarEntry
import java.util.jar.JarOutputStream
import java.util.zip.Deflater
import java.util.zip.GZIPOutputStream
import java.util.zip.ZipFile
import javax.tools.ToolProvider
import org.gradle.api.attributes.Attribute

buildscript {
    val r8Jar =
        java.io.File(
            rootProject.buildscript.classLoader
                .loadClass("com.android.tools.r8.R8")
                .protectionDomain
                .codeSource
                .location
                .toURI(),
        )
    dependencies {
        classpath(files(r8Jar))
    }
}

val androidBootClasspathProvider =
    providers.provider {
        val androidExt = extensions.getByName("android")
        @Suppress("UNCHECKED_CAST")
        androidExt.javaClass.getMethod("getBootClasspath").invoke(androidExt) as List<File>
    }

private data class DexHeaderMetrics(
    val rawBytes: Int,
    val gzipBytes: Int,
    val brotliBytes: Int?,
    val stringIds: Int,
    val typeIds: Int,
    val fieldIds: Int,
    val methodIds: Int,
    val classDefs: Int,
    val packageCodeBytes: Map<String, Int>,
)

private fun gzipLevel9Size(data: ByteArray): Int {
    val out = ByteArrayOutputStream((data.size / 2).coerceAtLeast(64))
    object : GZIPOutputStream(out) {
        init {
            def.setLevel(Deflater.BEST_COMPRESSION)
        }
    }.use { it.write(data) }
    return out.size()
}

private fun brotliQ11Size(data: ByteArray): Int? {
    val process =
        try {
            ProcessBuilder("brotli", "-q", "11", "-w", "24", "-c")
                .redirectErrorStream(false)
                .start()
        } catch (_: Exception) {
            return null
        }
    val writerThread =
        Thread {
            try {
                process.outputStream.use { it.write(data) }
            } catch (_: Exception) {
                // Process exited early; exit code check below handles failure.
            }
        }.apply { start() }
    val compressed = process.inputStream.use { it.readBytes() }
    val exit = process.waitFor()
    writerThread.join()
    return if (exit == 0) compressed.size else null
}

private fun parseReverseMapping(mappingFile: File): Map<String, String> {
    if (!mappingFile.isFile) return emptyMap()
    val reverse = HashMap<String, String>()
    mappingFile.forEachLine { line ->
        if (!line.startsWith("#") && !line.startsWith(" ") && line.contains(" -> ") && line.endsWith(":")) {
            val parts = line.removeSuffix(":").split(" -> ")
            if (parts.size == 2) {
                val orig = parts[0]
                val obfDesc = "L${parts[1].replace('.', '/')};"
                reverse[obfDesc] = orig
            }
        }
    }
    return reverse
}

private fun classifyPackageBucket(originalClassName: String): String =
    when {
        originalClassName.startsWith("io.adshield.android.") || originalClassName == "io.adshield.android" ->
            "io.adshield.android"
        originalClassName.startsWith("okhttp3.") ->
            "okhttp3"
        originalClassName.startsWith("okio.") ->
            "okio"
        originalClassName.startsWith("bench.") ->
            "bench"
        else ->
            "other_classes"
    }

private fun analyzeDexBytes(dexFiles: List<File>, mappingFile: File): DexHeaderMetrics {
    val reverseMap = parseReverseMapping(mappingFile)
    val buckets = LinkedHashMap<String, Int>()
    var rawBytes = 0
    var gzipBytes = 0
    var brotliSum = 0
    var brotliAvailable = true
    var totalStrings = 0
    var totalTypes = 0
    var totalFields = 0
    var totalMethods = 0
    var totalClasses = 0

    for (dexFile in dexFiles) {
        val bytes = dexFile.readBytes()
        rawBytes += bytes.size
        gzipBytes += gzipLevel9Size(bytes)
        val br = brotliQ11Size(bytes)
        if (br == null) {
            brotliAvailable = false
        } else {
            brotliSum += br
        }

        val buf = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)

        fun readUleb128(offset: Int): Pair<Int, Int> {
            var result = 0
            var shift = 0
            var pos = offset
            while (true) {
                val b = bytes[pos++].toInt() and 0xff
                result = result or ((b and 0x7f) shl shift)
                if ((b and 0x80) == 0) break
                shift += 7
            }
            return result to pos
        }

        val stringIdsSize = buf.getInt(56)
        val stringIdsOff = buf.getInt(60)
        val typeIdsSize = buf.getInt(64)
        val typeIdsOff = buf.getInt(68)
        val fieldIdsSize = buf.getInt(80)
        val methodIdsSize = buf.getInt(88)
        val classDefsSize = buf.getInt(96)
        val classDefsOff = buf.getInt(100)

        totalStrings += stringIdsSize
        totalTypes += typeIdsSize
        totalFields += fieldIdsSize
        totalMethods += methodIdsSize
        totalClasses += classDefsSize

        val strings = Array(stringIdsSize) { idx ->
            val dataOff = buf.getInt(stringIdsOff + idx * 4)
            val (_, start) = readUleb128(dataOff)
            var end = start
            while (end < bytes.size && bytes[end].toInt() != 0) end++
            String(bytes, start, end - start, Charsets.UTF_8)
        }
        val types = Array(typeIdsSize) { idx ->
            strings[buf.getInt(typeIdsOff + idx * 4)]
        }

        for (idx in 0 until classDefsSize) {
            val defOff = classDefsOff + idx * 32
            val classIdx = buf.getInt(defOff)
            val classDataOff = buf.getInt(defOff + 24)
            val desc = types[classIdx]
            val originalName =
                reverseMap[desc] ?: desc.removePrefix("L").removeSuffix(";").replace('/', '.')
            val bucket = classifyPackageBucket(originalName)

            var classBytes = 32 // class_def_item fixed record
            if (classDataOff != 0) {
                var pos = classDataOff
                val (staticFields, p1) = readUleb128(pos)
                val (instanceFields, p2) = readUleb128(p1)
                val (directMethods, p3) = readUleb128(p2)
                val (virtualMethods, p4) = readUleb128(p3)
                pos = p4

                repeat(staticFields + instanceFields) {
                    val (_, f1) = readUleb128(pos)
                    val (_, f2) = readUleb128(f1)
                    pos = f2
                }

                repeat(directMethods + virtualMethods) {
                    val (_, m1) = readUleb128(pos)
                    val (_, m2) = readUleb128(m1)
                    val (codeOff, m3) = readUleb128(m2)
                    pos = m3
                    if (codeOff != 0) {
                        val triesSize = buf.getShort(codeOff + 6).toInt() and 0xffff
                        val insnsSize = buf.getInt(codeOff + 12)
                        // code_item header (16 B) + insns (2 B each) + optional padding/tries
                        var codeSize = 16 + insnsSize * 2
                        if (triesSize > 0) {
                            if (insnsSize % 2 != 0) codeSize += 2
                            codeSize += triesSize * 8
                        }
                        classBytes += codeSize
                    }
                }
                classBytes += (pos - classDataOff)
            }
            buckets[bucket] = (buckets[bucket] ?: 0) + classBytes
        }
    }

    return DexHeaderMetrics(
        rawBytes = rawBytes,
        gzipBytes = gzipBytes,
        brotliBytes = if (brotliAvailable) brotliSum else null,
        stringIds = totalStrings,
        typeIds = totalTypes,
        fieldIds = totalFields,
        methodIds = totalMethods,
        classDefs = totalClasses,
        packageCodeBytes = buckets,
    )
}

private fun jsonString(value: String): String =
    buildString {
        append('"')
        for (ch in value) {
            when (ch) {
                '\\' -> append("\\\\")
                '"' -> append("\\\"")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> append(ch)
            }
        }
        append('"')
    }

val measureDetectionSdkSize by tasks.registering {
    group = "verification"
    description =
        "Measures minified Detection SDK DEX/gzip/brotli size in-process via AGP R8 (<10s) " +
        "for With OkHttp and Without OkHttp host profiles."
    dependsOn("assembleRelease")

    val releaseAar = layout.buildDirectory.file("outputs/aar/adshield-release.aar")
    val workDir = layout.buildDirectory.dir("detection-sdk-size")
    val reportFile = layout.buildDirectory.file("reports/detection-sdk-size.json")
    val readmeFile = rootProject.file("README.md")
    val readmeVersion =
        readmeFile
            .takeIf { it.isFile }
            ?.readText(Charsets.UTF_8)
            ?.let { Regex("""adshield-android:([0-9]+\.[0-9]+\.[0-9]+[^\s"'`)]*)""").find(it)?.groupValues?.get(1) }
    val sdkVersionProp = providers.gradleProperty("version").orElse(readmeVersion ?: "0.0.0-dev")
    val artifactType = Attribute.of("artifactType", String::class.java)

    val runtimeArtifacts =
        configurations.named("releaseRuntimeClasspath").map { config ->
            config.incoming.artifactView {
                attributes {
                    attribute(artifactType, "android-classes-jar")
                }
            }.artifacts
        }
    val runtimeConsumerRules =
        configurations.named("releaseRuntimeClasspath").map { config ->
            config.incoming.artifactView {
                lenient(true)
                attributes {
                    attribute(artifactType, "android-consumer-proguard-rules")
                }
            }.files
        }
    val compileClassJars =
        configurations.named("releaseCompileClasspath").map { config ->
            config.incoming.artifactView {
                attributes {
                    attribute(artifactType, "android-classes-jar")
                }
            }.files
        }

    inputs.file(releaseAar)
    inputs.files(runtimeConsumerRules)
    inputs.files(compileClassJars)
    inputs.property("sdkVersion", sdkVersionProp)
    outputs.file(reportFile)

    doLast {
        val totalStartNs = System.nanoTime()
        val root = workDir.get().asFile
        delete(root)
        root.mkdirs()

        val sdkClassesJar = File(root, "sdk-classes.jar")
        var sdkProguardTxt: File? = null
        var nativeSoBytes = 0
        var assetsBytes = 0
        ZipFile(releaseAar.get().asFile).use { aar ->
            val classesEntry = aar.getEntry("classes.jar")
                ?: error("classes.jar missing from ${releaseAar.get().asFile}")
            aar.getInputStream(classesEntry).use { sdkClassesJar.writeBytes(it.readBytes()) }

            val proguardEntry = aar.getEntry("proguard.txt")
            if (proguardEntry != null && !proguardEntry.isDirectory) {
                val bytes = aar.getInputStream(proguardEntry).use { it.readBytes() }
                if (bytes.isNotEmpty()) {
                    sdkProguardTxt = File(root, "sdk-proguard.txt").apply { writeBytes(bytes) }
                }
            }

            val entries = aar.entries()
            while (entries.hasMoreElements()) {
                val entry = entries.nextElement()
                if (entry.isDirectory) continue
                val name = entry.name
                val size =
                    if (entry.size >= 0) {
                        entry.size.toInt()
                    } else {
                        aar.getInputStream(entry).use { it.readBytes().size }
                    }
                if (name.endsWith(".so")) {
                    nativeSoBytes += size
                } else if (name.startsWith("assets/")) {
                    assetsBytes += size
                }
            }
        }

        val okhttpAndOkioJars = mutableListOf<File>()
        val otherRuntimeLibJars = mutableListOf<File>()
        val jarProguardRules = mutableListOf<File>()
        var publicSuffixBytes: ByteArray? = null
        var okhttpVersion = "3.12.13"
        var okioVersion = "1.15.0"

        for (artifact in runtimeArtifacts.get()) {
            val f = artifact.file
            if (!f.isFile || !f.name.endsWith(".jar")) continue
            val id = artifact.id.componentIdentifier.displayName
            when {
                id.startsWith("com.squareup.okhttp3:okhttp:") -> {
                    okhttpVersion = id.substringAfter("com.squareup.okhttp3:okhttp:")
                    okhttpAndOkioJars += f
                    ZipFile(f).use { zip ->
                        val entry = zip.getEntry("okhttp3/internal/publicsuffix/publicsuffixes.gz")
                        if (entry != null) {
                            publicSuffixBytes = zip.getInputStream(entry).use { it.readBytes() }
                        }
                        val zipEntries = zip.entries()
                        while (zipEntries.hasMoreElements()) {
                            val ze = zipEntries.nextElement()
                            if (!ze.isDirectory && ze.name.startsWith("META-INF/proguard/") && ze.name.endsWith(".pro")) {
                                val ruleFile = File(root, "okhttp-${jarProguardRules.size}.pro")
                                zip.getInputStream(ze).use { ruleFile.writeBytes(it.readBytes()) }
                                jarProguardRules += ruleFile
                            }
                        }
                    }
                }
                id.startsWith("com.squareup.okio:okio:") -> {
                    okioVersion = id.substringAfter("com.squareup.okio:okio:")
                    okhttpAndOkioJars += f
                    ZipFile(f).use { zip ->
                        val zipEntries = zip.entries()
                        while (zipEntries.hasMoreElements()) {
                            val ze = zipEntries.nextElement()
                            if (!ze.isDirectory && ze.name.startsWith("META-INF/proguard/") && ze.name.endsWith(".pro")) {
                                val ruleFile = File(root, "okio-${jarProguardRules.size}.pro")
                                zip.getInputStream(ze).use { ruleFile.writeBytes(it.readBytes()) }
                                jarProguardRules += ruleFile
                            }
                        }
                    }
                }
                else -> otherRuntimeLibJars += f
            }
        }

        check(okhttpAndOkioJars.size >= 2) {
            "okhttp/okio not found on releaseRuntimeClasspath: $okhttpAndOkioJars"
        }
        val psBytes = publicSuffixBytes
            ?: error("okhttp3/internal/publicsuffix/publicsuffixes.gz missing from okhttp JAR")

        val psRawBytes = psBytes.size
        val psGzipBytes = gzipLevel9Size(psBytes)
        val psBrotliBytes = brotliQ11Size(psBytes)

        val okhttpPathSet = okhttpAndOkioJars.map { it.canonicalPath }.toSet()
        val compileLibJars =
            compileClassJars.get().files
                .filter { it.isFile && it.name.endsWith(".jar") && it.canonicalPath !in okhttpPathSet }
        val baseLibJars =
            (androidBootClasspathProvider.get() + otherRuntimeLibJars + compileLibJars)
                .distinctBy { it.canonicalPath }

        fun compileStubJar(name: String, sources: Map<String, String>): File {
            val srcDir = File(root, "src-$name").apply { mkdirs() }
            val clsDir = File(root, "cls-$name").apply { mkdirs() }
            val javaFiles =
                sources.map { (rel, content) ->
                    File(srcDir, rel).apply {
                        parentFile.mkdirs()
                        writeText(content)
                    }
                }
            val cp = files(baseLibJars, okhttpAndOkioJars, sdkClassesJar).asPath
            val javac =
                ToolProvider.getSystemJavaCompiler()
                    ?: error("System Java compiler (JDK) is required to run :adshield:measureDetectionSdkSize")
            val javacArgs =
                listOf("--release", "17", "-classpath", cp, "-d", clsDir.absolutePath) +
                    javaFiles.map { it.absolutePath }
            check(javac.run(null, null, null, *javacArgs.toTypedArray()) == 0) {
                "Failed to compile synthetic host stub '$name'"
            }
            val outJar = File(root, "$name.jar")
            JarOutputStream(outJar.outputStream()).use { jarOut ->
                clsDir.walkTopDown().filter { it.isFile }.forEach { classFile ->
                    val entryName = classFile.relativeTo(clsDir).path.replace(File.separatorChar, '/')
                    jarOut.putNextEntry(JarEntry(entryName))
                    jarOut.write(classFile.readBytes())
                    jarOut.closeEntry()
                }
            }
            return outJar
        }

        val syntheticDetectionR =
            """
            package io.adshield.android;

            public final class R {
                public static final class string {
                    public static final int adshield_sdk_version = 0x7f010001;
                }
            }
            """.trimIndent()

        val b0StubSource =
            """
            package bench;

            import android.content.Context;
            import java.util.Map;

            public final class DetectionSizeHostStub {
                public static boolean invoke(Context ctx, String endpoint, Map<String, String> kv, boolean enabled) {
                    return ctx != null && endpoint != null && kv != null && enabled;
                }
            }
            """.trimIndent()

        val sdkStubSource =
            """
            package bench;

            import android.content.Context;
            import io.adshield.android.AdShield;
            import java.util.Map;

            public final class DetectionSizeHostStub {
                public static boolean invoke(Context ctx, String endpoint, Map<String, String> kv, boolean enabled) {
                    AdShield.setEnabled(enabled);
                    AdShield.configure(endpoint);
                    AdShield.configure(endpoint, kv);
                    AdShield.measure(ctx);
                    return AdShield.enabled;
                }
            }
            """.trimIndent()

        val stubB0Jar = compileStubJar("stub-b0", mapOf("bench/DetectionSizeHostStub.java" to b0StubSource))
        val stubSdkJar =
            compileStubJar(
                "stub-sdk",
                mapOf(
                    "bench/DetectionSizeHostStub.java" to sdkStubSource,
                    "io/adshield/android/R.java" to syntheticDetectionR,
                ),
            )

        val transitiveRuleFiles =
            runtimeConsumerRules.get().files.filter { it.isFile && it.length() > 0 }.map { it.toPath() }
        val keepStubRules =
            listOf(
                "-keep class bench.DetectionSizeHostStub { *; }",
                "-dontwarn android.**",
                "-dontwarn kotlin.**",
                "-dontwarn kotlinx.**",
                "-dontwarn org.codehaus.mojo.animal_sniffer.**",
                "-dontwarn javax.annotation.**",
                "-dontwarn org.conscrypt.**",
                "-dontwarn org.openjsse.**",
                "-dontwarn org.bouncycastle.**",
            )

        fun runDirectR8(
            name: String,
            programFiles: List<File>,
            libraryFiles: List<File>,
            ruleFiles: List<java.nio.file.Path>,
        ): Pair<DexHeaderMetrics, Long> {
            val outDir = File(root, "dex-$name").apply { mkdirs() }
            val mappingFile = File(root, "mapping-$name.txt")
            val errors = mutableListOf<String>()
            val handler =
                object : DiagnosticsHandler {
                    override fun error(error: Diagnostic) {
                        errors += error.diagnosticMessage
                    }

                    override fun warning(warning: Diagnostic) = Unit

                    override fun info(info: Diagnostic) = Unit
                }

            val startNs = System.nanoTime()
            try {
                val builder =
                    R8Command.builder(handler)
                        .setMode(CompilationMode.RELEASE)
                        .setMinApiLevel(21)
                        .setProguardCompatibility(false)
                        .addProgramFiles(programFiles.map { it.toPath() })
                        .addLibraryFiles(libraryFiles.map { it.toPath() })
                        .addProguardConfiguration(keepStubRules, Origin.unknown())
                        .setProguardMapOutputPath(mappingFile.toPath())
                        .setOutput(outDir.toPath(), OutputMode.DexIndexed)
                if (ruleFiles.isNotEmpty()) {
                    builder.addProguardConfigurationFiles(ruleFiles)
                }
                R8.run(builder.build())
            } catch (failure: CompilationFailedException) {
                throw IllegalStateException(
                    "Direct R8 size pass '$name' failed:\n${errors.joinToString("\n")}",
                    failure,
                )
            }
            val elapsedMs = (System.nanoTime() - startNs) / 1_000_000L
            check(errors.isEmpty()) {
                "Direct R8 size pass '$name' emitted errors:\n${errors.joinToString("\n")}"
            }
            val dexFiles =
                outDir.listFiles { f -> f.isFile && f.name.endsWith(".dex") }?.sortedBy { it.name }.orEmpty()
            check(dexFiles.isNotEmpty()) { "Direct R8 pass '$name' emitted no DEX files" }
            return analyzeDexBytes(dexFiles, mappingFile) to elapsedMs
        }

        val sdkRulePaths = listOfNotNull(sdkProguardTxt?.toPath()) + transitiveRuleFiles
        val withoutOkHttpRulePaths = sdkRulePaths + jarProguardRules.map { it.toPath() }

        // Pass 0: Baseline stub only
        val (b0Metrics, b0Ms) =
            runDirectR8(
                name = "b0",
                programFiles = listOf(stubB0Jar),
                libraryFiles = baseLibJars + okhttpAndOkioJars,
                ruleFiles = emptyList(),
            )

        // Pass 1: Detection SDK With OkHttp (okhttp + okio on --lib)
        val (withMetrics, withMs) =
            runDirectR8(
                name = "with-okhttp",
                programFiles = listOf(stubSdkJar, sdkClassesJar),
                libraryFiles = baseLibJars + okhttpAndOkioJars,
                ruleFiles = sdkRulePaths,
            )

        // Pass 2: Detection SDK Without OkHttp (okhttp + okio moved to --program + publicsuffixes.gz)
        val (withoutMetrics, withoutMs) =
            runDirectR8(
                name = "without-okhttp",
                programFiles = listOf(stubSdkJar, sdkClassesJar) + okhttpAndOkioJars,
                libraryFiles = baseLibJars,
                ruleFiles = withoutOkHttpRulePaths,
            )

        val totalMs = (System.nanoTime() - totalStartNs) / 1_000_000L

        fun subtractStub(m: DexHeaderMetrics, extraRaw: Int, extraGzip: Int, extraBrotli: Int?): Map<String, Any?> {
            val installDelta = (m.rawBytes - b0Metrics.rawBytes) + extraRaw
            val gzipDelta = (m.gzipBytes - b0Metrics.gzipBytes) + extraGzip
            val brotliDelta =
                if (m.brotliBytes != null && b0Metrics.brotliBytes != null && (extraRaw == 0 || extraBrotli != null)) {
                    (m.brotliBytes - b0Metrics.brotliBytes) + (extraBrotli ?: 0)
                } else {
                    null
                }
            val dexInstallDelta = m.rawBytes - b0Metrics.rawBytes
            val detCode = m.packageCodeBytes["io.adshield.android"] ?: 0
            val okhttpCode = m.packageCodeBytes["okhttp3"] ?: 0
            val okioCode = m.packageCodeBytes["okio"] ?: 0
            val benchCode = (m.packageCodeBytes["bench"] ?: 0) - (b0Metrics.packageCodeBytes["bench"] ?: 0)
            val otherClassCode = m.packageCodeBytes["other_classes"] ?: 0
            val dexPoolsAndHeaders = dexInstallDelta - (detCode + okhttpCode + okioCode + benchCode + otherClassCode)
            return linkedMapOf(
                "install_bytes" to installDelta,
                "dex_raw_bytes" to dexInstallDelta,
                "gzip_bytes" to gzipDelta,
                "brotli_bytes" to brotliDelta,
                "publicsuffixes_raw_bytes" to extraRaw,
                "publicsuffixes_gzip_bytes" to extraGzip,
                "publicsuffixes_brotli_bytes" to (if (extraRaw > 0) extraBrotli else 0),
                "dex_counts" to linkedMapOf(
                    "classes" to (m.classDefs - b0Metrics.classDefs),
                    "methods" to (m.methodIds - b0Metrics.methodIds),
                    "fields" to (m.fieldIds - b0Metrics.fieldIds),
                    "strings" to (m.stringIds - b0Metrics.stringIds),
                ),
                "breakdown" to linkedMapOf(
                    "io_adshield_android_code_bytes" to detCode,
                    "okhttp3_code_bytes" to okhttpCode,
                    "okio_code_bytes" to okioCode,
                    "publicsuffixes_bytes" to extraRaw,
                    "stub_overhead_bytes" to benchCode,
                    "other_classes_code_bytes" to otherClassCode,
                    "dex_pools_and_headers_bytes" to dexPoolsAndHeaders,
                ),
            )
        }

        fun toJson(value: Any?): String =
            when (value) {
                null -> "null"
                is Boolean, is Number -> value.toString()
                is String -> jsonString(value)
                is Map<*, *> ->
                    value.entries.joinToString(prefix = "{\n", postfix = "\n}", separator = ",\n") { (k, v) ->
                        "  ${jsonString(k.toString())}: ${toJson(v).replace("\n", "\n  ")}"
                    }
                else -> jsonString(value.toString())
            }

        val withSummary = subtractStub(withMetrics, extraRaw = 0, extraGzip = 0, extraBrotli = 0)
        val withoutSummary =
            subtractStub(
                withoutMetrics,
                extraRaw = psRawBytes,
                extraGzip = psGzipBytes,
                extraBrotli = psBrotliBytes,
            )

        val payload =
            linkedMapOf(
                "mode" to "direct-r8",
                "version" to sdkVersionProp.get(),
                "dependencies" to linkedMapOf(
                    "okhttp" to okhttpVersion,
                    "okio" to okioVersion,
                ),
                "invariants" to linkedMapOf(
                    "native_so_bytes" to nativeSoBytes,
                    "assets_bytes" to assetsBytes,
                ),
                "timing_ms" to linkedMapOf(
                    "r8_b0_ms" to b0Ms,
                    "r8_with_okhttp_ms" to withMs,
                    "r8_without_okhttp_ms" to withoutMs,
                    "total_ms" to totalMs,
                ),
                "with_okhttp" to withSummary,
                "without_okhttp" to withoutSummary,
            )

        val out = reportFile.get().asFile
        out.parentFile.mkdirs()
        out.writeText(toJson(payload) + "\n", Charsets.UTF_8)

        logger.lifecycle(
            "Direct-R8 Detection SDK size (${sdkVersionProp.get()}) in ${totalMs} ms " +
                "(R8: b0=${b0Ms}ms, withOkHttp=${withMs}ms, withoutOkHttp=${withoutMs}ms): " +
                "WithOkHttp gzip=+${withSummary["gzip_bytes"]} B, brotli=+${withSummary["brotli_bytes"]} B, install=+${withSummary["install_bytes"]} B | " +
                "WithoutOkHttp gzip=+${withoutSummary["gzip_bytes"]} B, brotli=+${withoutSummary["brotli_bytes"]} B, install=+${withoutSummary["install_bytes"]} B",
        )
    }
}
