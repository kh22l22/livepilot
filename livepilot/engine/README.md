# tinyasr.dll

[TinyASR](https://github.com/dkaraush/tinyasr) speech recognition engine for 64-bit Windows, built from the unmodified source at commit `388ffb2eb7d3ba39d9c6b39272f2d6a47b1dc454`. Licensed under the [Apache License 2.0](LICENSE). LivePilot loads it only when you choose TinyASR under `Speech recognition`. Models are not included; they are downloaded from [Hugging Face](https://huggingface.co/TelegramMessenger/TinyASR).

SHA-256: `45ad1b8eebdd75e13a55e7cdbff4a6ed584fd0ad6fab2364c01d3a45c5987cba`

To build it yourself (Rust 1.101.0, x86_64-pc-windows-msvc), run this in the TinyASR folder with `RUSTFLAGS=-C target-feature=+crt-static`:

```
cargo rustc --release --features c-api --crate-type cdylib
```
