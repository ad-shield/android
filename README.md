# AdShield Android SDK

## Installation

Add the dependency to your `build.gradle.kts`:

```gradle
implementation("io.ad-shield:adshield-android:0.1.0")
```

## Usage

```kotlin
// In your Application.onCreate()
AdShield.configure(endpoint = "https://example.ad-shield.io/config") // Contact Ad-Shield to obtain your endpoint
AdShield.measure(this)
```

Contact Ad-Shield to obtain your endpoint URL.

### Parameters

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `endpoint` | `String` | Yes | Configuration endpoint URL provided by Ad-Shield. |
| `kv` | `Map<String, String>` | No | Custom key-value pairs for segmenting report data. Used to break down metrics by custom dimensions (e.g., user type, app section). Defaults to empty. |

#### Example with KV (Kotlin)

```kotlin
AdShield.configure(
    endpoint = "https://example.ad-shield.io/config",
    kv = mapOf("user_type" to "new", "segment" to "premium")
)
AdShield.measure(this)
```

#### Example with KV (Java)

```java
Map<String, String> kv = new HashMap<>();
kv.put("user_type", "new");
kv.put("segment", "premium");

AdShield.configure("https://example.ad-shield.io/config", kv);
AdShield.measure(this);
```

## SDK Size

<!-- sdk-size:start -->
| Host App Profile | Download Size | Install Size |
| --- | ---: | ---: |
| With OkHttp (typical Android app) | ~8 KB | ~15 KB |
| Without OkHttp | ~120 KB | ~206 KB |

- Measured for `v0.1.0` (`isMinifyEnabled = true`, release build). Pure bytecode: **0 KB** native `.so` libraries or assets.
- **Download size** is the conservative `gzip` Google Play transfer estimate (modern Play Store Brotli delivery is typically smaller); **install size** is the uncompressed DEX footprint.
- Measured via automated release R8 sizing; actual `.aab` delta in a full publisher app is typically slightly smaller due to shared DEX pools and host R8 optimization. If the host app does not already include OkHttp, this SDK adds `okhttp` and `okio` at runtime.
<!-- sdk-size:end -->

## License

Copyright (c) 2026-present Ad-Shield Inc. All rights reserved.

This software is proprietary and confidential. No part of this software may be reproduced, distributed, modified, reverse-engineered, or used in any form without prior written permission from Ad-Shield Inc.

This software is provided "as is" without warranty of any kind. Ad-Shield Inc. shall not be liable for any damages arising from the use of this software.

Unauthorized use, copying, or distribution of this software is strictly prohibited and may result in legal action.
