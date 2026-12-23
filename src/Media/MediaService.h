#pragma once
#include <Arduino.h>
#include <ArduinoJson.h>
#include <LittleFS.h>
#include <ProtoGC.h>
#include <esp_heap_caps.h>
#include "../Materials/RGBColor.h"
#include "MediaCodec.h"
#include "BuiltinMedia.h"

// BLE callbacks only copy bounded packets/commands. All allocation, decode,
// flash I/O and mode changes run on the render/main-loop core.
namespace MediaService {
constexpr uint32_t MaxFlashFile = 1024 * 1024;
constexpr uint32_t MaxCardFile = 8 * 1024 * 1024;
constexpr unsigned FlashSlots = 8;
constexpr unsigned CardSlots = 48;
constexpr size_t PacketCapacity = MediaCodec::MaxFrame + 4;
enum class Mode : uint8_t { Face, Stream, File, Builtin };
inline Mode mode = Mode::Face;
inline portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
inline char command[512] = {};
inline bool commandPending = false, disconnected = false;
inline uint8_t* packet = nullptr;
inline ProtoRGBColor* front = nullptr;
inline ProtoRGBColor* scratch = nullptr;
inline bool packetReady = false;
inline uint8_t acceptedKind = 0;
inline uint8_t packetKind = 0;
inline uint32_t packetId = 0, packetSize = 0, packetOffset = 0;
inline uint32_t lastRxMs = 0, lastStreamMs = 0, framesShown = 0;
inline uint16_t chunkBytes = 20;
inline uint32_t streamHash = 0;   // hash of the stream frame now in `front`; 0 = none, so no "only what changed" frame fits
inline File upload, playback;
inline uint32_t uploadSize = 0, uploadOffset = 0, uploadHash = 2166136261u, expectedHash = 0;
inline uint32_t uploadTouched = 0;
inline unsigned uploadSlot = 0;
inline char uploadName[97] = {};
inline const BuiltinMedia::Clip* builtin = nullptr;
inline uint32_t playOffset = 12, nextFrameMs = 0;
inline uint16_t frameCount = 0, playFrame = 0;
inline int selectedSlot = -1;
using Reply = void (*)(const String&);
// Commands/packets that came from the Pi serial link answer there, whoever calls Poll().
inline Reply piReply = nullptr;
inline bool commandFromPi = false, packetFromPi = false;
// What is playing, for the OLED and the Pi status line.
inline char currentName[41] = {};
// Upload target: a clip slot, or a system file that replaces a flash file (applied on reboot).
inline const char* uploadTarget = nullptr;
inline void SetName(const char* n) {
    size_t i = 0;
    for (; n && n[i] && i + 1 < sizeof(currentName); ++i) currentName[i] = n[i];
    currentName[i] = 0;
}

// Where saved clips (and Pi-pushed face/animation files) live: the SD card when one is
// mounted (set from main after SdImport), otherwise the internal LittleFS.
inline fs::FS* card = nullptr;
inline uint64_t (*cardFree)() = nullptr;
inline fs::FS& Store() { return card ? *card : static_cast<fs::FS&>(LittleFS); }
inline uint64_t FreeBytes() {
    if (card && cardFree) return cardFree();
    return LittleFS.totalBytes() - LittleFS.usedBytes();
}
inline bool OnCard() { return card != nullptr; }
inline unsigned SlotCount() { return card ? CardSlots : FlashSlots; }
inline uint32_t MaxFileBytes() { return card ? MaxCardFile : MaxFlashFile; }
inline bool Active() { return mode != Mode::Face; }
inline const char* ModeName() {
    switch (mode) { case Mode::Stream: return "stream"; case Mode::File: return "gif";
        case Mode::Builtin: return "builtin"; default: return "face"; }
}
inline String Path(unsigned slot) { return String("/media/gif") + slot + ".ptm"; }
inline String NamePath(unsigned slot) { return String("/media/gif") + slot + ".name"; }
inline bool EnsureBuffers() {
    if (packet) return true;
    auto* p = static_cast<uint8_t*>(heap_caps_malloc(PacketCapacity, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    auto* f = static_cast<ProtoRGBColor*>(heap_caps_malloc(MediaCodec::Pixels * sizeof(ProtoRGBColor), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    auto* s = static_cast<ProtoRGBColor*>(heap_caps_malloc(MediaCodec::Pixels * sizeof(ProtoRGBColor), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!p || !f || !s) { heap_caps_free(p); heap_caps_free(f); heap_caps_free(s); return false; }
    memset(f, 0, MediaCodec::Pixels * sizeof(ProtoRGBColor));
    front = f; scratch = s;
    portENTER_CRITICAL(&mux); packet = p; portEXIT_CRITICAL(&mux);
    return true;
}
inline void ResetPacket() {
    portENTER_CRITICAL(&mux);
    packetOffset = packetSize = 0; packetReady = false;
    portEXIT_CRITICAL(&mux);
}
inline void Stop() {
    playback.close(); builtin = nullptr; mode = Mode::Face; selectedSlot = -1; currentName[0] = 0;
    portENTER_CRITICAL(&mux); acceptedKind = 0; portEXIT_CRITICAL(&mux);
    ResetPacket();
}
inline void AbortUpload() {
    if (upload) { upload.close(); Store().remove("/media/.upload"); }
    uploadSize = uploadOffset = 0;
}
inline void Disconnect() {
    portENTER_CRITICAL(&mux); disconnected = true; commandPending = false; portEXIT_CRITICAL(&mux);
}
inline bool Submit(JsonDocument& doc, bool fromPi = false) {
    char text[512];
    const size_t n = measureJson(doc);
    if (n >= sizeof(text)) return false;
    serializeJson(doc, text, sizeof(text));
    portENTER_CRITICAL(&mux);
    const bool accepted = !commandPending;
    if (accepted) { memcpy(command, text, n + 1); commandPending = true; commandFromPi = fromPi; }
    portEXIT_CRITICAL(&mux);
    return accepted;
}
// Whole packet from the Pi serial link (main loop only).
// Returns 0 while the previous packet is still being processed (caller keeps it and retries),
// 1 when taken, 2 when dropped because no stream/upload is open (the caller sends a nack).
inline int ReceivePacket(uint8_t kind, const uint8_t* data, size_t n) {
    if (!n || n > PacketCapacity || (kind != 1 && kind != 2)) return 2;
    int result;
    portENTER_CRITICAL(&mux);
    if (!packet || kind != acceptedKind) result = 2;
    else if (packetReady || packetOffset) result = 0;
    else {
        memcpy(packet, data, n);
        packetId = (packetId + 1) & 0xFFFF; packetKind = kind; packetSize = n; packetOffset = n;
        packetReady = true; packetFromPi = true; lastRxMs = millis();
        result = 1;
    }
    portEXIT_CRITICAL(&mux);
    return result;
}
// 16-byte envelope: 'PM', version 1, kind (1 frame/2 file block),
// uint32 transfer id, uint32 fragment offset, uint32 total, then payload.
inline bool Receive(const uint8_t* data, size_t n) {
    if (n < 2 || data[0] != 'P' || data[1] != 'M') return false;
    if (n <= 16 || n > 244 || data[2] != 1 || (data[3] != 1 && data[3] != 2)) return true;
    const uint32_t id = MediaCodec::U32(data + 4), off = MediaCodec::U32(data + 8), total = MediaCodec::U32(data + 12);
    const size_t bytes = n - 16;
    if (!total || total > PacketCapacity || off > total || bytes > total - off) return true;
    portENTER_CRITICAL(&mux);
    if (packet && !packetReady && data[3] == acceptedKind) {
        if (off == 0) { packetId = id; packetKind = data[3]; packetSize = total; packetOffset = 0; packetFromPi = false; }
        if (id == packetId && data[3] == packetKind && total == packetSize && off == packetOffset) {
            memcpy(packet + off, data + 16, bytes);
            packetOffset += bytes; lastRxMs = millis();
            packetReady = packetOffset == total;
        }
    }
    portEXIT_CRITICAL(&mux);
    return true;
}
inline size_t ReadAt(uint32_t offset, uint8_t* dest, size_t n) {
    if (builtin) {
        if (offset > builtin->size || n > builtin->size - offset) return 0;
        memcpy(dest, builtin->data + offset, n); return n;
    }
    if (!playback.seek(offset)) return 0;
    return playback.read(dest, n);
}
inline bool Validate(File& file) {
    uint8_t header[12];
    if (file.size() < 12 || file.size() > MaxFileBytes() || file.read(header, 12) != 12 || !MediaCodec::Header(header, 12)) return false;
    const uint16_t count = MediaCodec::U16(header + 6);
    for (unsigned i = 0; i < count; ++i) {
        uint8_t fh[4];
        if (file.read(fh, 4) != 4) return false;
        const size_t n = MediaCodec::U16(fh + 2);
        if (MediaCodec::U16(fh) < 20 || !n || n > MediaCodec::MaxFrame || file.read(packet, n) != n
            || !MediaCodec::Decode(packet, n, scratch)) return false;
        yield();
    }
    return file.position() == file.size();
}
inline bool BeginPlayback(unsigned slot, const char* name) {
    File candidate;
    const BuiltinMedia::Clip* clip = nullptr;
    if (name && *name) {
        for (const auto& c : BuiltinMedia::Clips) if (strcmp(name, c.name) == 0) clip = &c;
        if (!clip) return false;
    } else {
        if (slot >= SlotCount()) return false;
        candidate = Store().open(Path(slot), "r");
        // Clips were fully checked when uploaded; only check the header here so a big clip
        // on the card starts instantly. TickPlayback stops on any bad frame.
        uint8_t hh[12];
        if (!candidate || candidate.size() > MaxFileBytes() || candidate.read(hh, 12) != 12 || !MediaCodec::Header(hh, 12)) return false;
    }
    uint8_t h[12];
    if (clip) memcpy(h, clip->data, 12);
    else { candidate.seek(0); candidate.read(h, 12); }
    Stop();
    playback = candidate; builtin = clip; frameCount = MediaCodec::U16(h + 6);
    playFrame = 0; playOffset = 12; nextFrameMs = millis();
    mode = clip ? Mode::Builtin : Mode::File; selectedSlot = clip ? -1 : int(slot);
    return true;
}
inline void PublishFrame() { memcpy(front, scratch, MediaCodec::Pixels * sizeof(ProtoRGBColor)); ++framesShown; }
// Separate picture for the right panel while the Pi streams (kind 5 packets), e.g. plane details
// next to the radar. Stored bottom-up like the face buffer, so the panel fill can use it as is.
inline ProtoRGBColor* right = nullptr;
inline uint32_t rightMs = 0;
inline bool ReceiveRight(const uint8_t* data, size_t n) {
    if (mode != Mode::Stream) return false;
    if (!right) right = static_cast<ProtoRGBColor*>(heap_caps_malloc(MediaCodec::Pixels * sizeof(ProtoRGBColor), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (!right || !MediaCodec::Decode(data, n, right)) return false;
    constexpr int W = 64, H = 32;
    for (int y = 0; y < H / 2; ++y)
        for (int x = 0; x < W; ++x) {
            ProtoRGBColor t = right[y * W + x];
            right[y * W + x] = right[(H - 1 - y) * W + x];
            right[(H - 1 - y) * W + x] = t;
        }
    rightMs = millis();
    return true;
}
// The right-panel picture, while one arrived in the last 3 s of a stream; otherwise nullptr.
inline const uint8_t* RightPanel() {
    if (!right || mode != Mode::Stream || millis() - rightMs > 3000) return nullptr;
    return reinterpret_cast<const uint8_t*>(right);
}
inline void CopyTo(ProtoRGBColor* colors) {
    if (front && colors) memcpy(colors, front, MediaCodec::Pixels * sizeof(ProtoRGBColor));
}
inline void TickPlayback(uint32_t now) {
    if ((mode != Mode::File && mode != Mode::Builtin) || int32_t(now - nextFrameMs) < 0) return;
    uint8_t fh[4];
    if (ReadAt(playOffset, fh, 4) != 4) { Stop(); return; }
    const uint16_t delayMs = MediaCodec::U16(fh), n = MediaCodec::U16(fh + 2);
    if (n > MediaCodec::MaxFrame || ReadAt(playOffset + 4, packet, n) != n || !MediaCodec::Decode(packet, n, scratch)) { Stop(); return; }
    PublishFrame();
    nextFrameMs += delayMs;
    // A long menu/flash stall slows playback; never spin to catch up unboundedly.
    if (int32_t(now - nextFrameMs) > 250) nextFrameMs = now + delayMs;
    if (++playFrame == frameCount) { playFrame = 0; playOffset = 12; }
    else playOffset += 4 + n;
}
inline void Poll(Reply reply) {
    const uint32_t now = millis();
    bool lost;
    char text[512] = {};
    bool textFromPi = false;
    portENTER_CRITICAL(&mux);
    lost = disconnected; disconnected = false;
    if (commandPending) { memcpy(text, command, sizeof(text)); commandPending = false; textFromPi = commandFromPi; }
    portEXIT_CRITICAL(&mux);
    const Reply bleReply = reply;
    if (textFromPi && piReply) reply = piReply;
    if (lost) { if (mode == Mode::Stream) Stop(); AbortUpload(); ResetPacket(); }
    if (upload && now - uploadTouched > 15000 && now - lastRxMs > 15000) { AbortUpload(); Stop(); }
    if (mode == Mode::Stream && now - lastStreamMs > 2500 && now - lastRxMs > 2500) Stop();
    if (text[0]) {
        BasicJsonDocument<protogc::ProtoJsonPsramAllocator> cmd(1024), response(2048);
        deserializeJson(cmd, text);
        const String op = cmd["op"] | "";
        response["op"] = "media.reply"; response["rid"] = cmd["rid"] | 0u;
        bool ok = EnsureBuffers();
        const unsigned slot = cmd["slot"] | SlotCount();
        const char* error = "invalid_request";
        if (ok && op == "media.stop") { AbortUpload(); Stop(); ok = true; }
        else if (ok && op == "media.stream") {
            AbortUpload(); Stop(); streamHash = 0; memset(front, 0, MediaCodec::Pixels * sizeof(ProtoRGBColor));
            mode = Mode::Stream; lastStreamMs = now; SetName(cmd["name"] | "Pi stream");
            portENTER_CRITICAL(&mux); acceptedKind = 1; portEXIT_CRITICAL(&mux);
        } else if (ok && op == "media.play") {
            AbortUpload(); Stop(); ok = BeginPlayback(slot, cmd["builtin"] | ""); error = "clip_invalid";
            if (ok && builtin) SetName(builtin->name);
            else if (ok) {
                File label = Store().open(NamePath(slot), "r");
                String n = (label && label.size() <= 96) ? label.readString() : String("clip ") + slot;
                SetName(n.c_str());
            }
        } else if (ok && op == "media.delete") {
            if (mode == Mode::File && selectedSlot == int(slot)) Stop();
            ok = slot < SlotCount() && Store().remove(Path(slot));
            if (ok) Store().remove(NamePath(slot));
        } else if (ok && op == "media.upload.begin") {
            const uint32_t size = cmd["size"] | 0u;
            AbortUpload(); Stop();
            const uint64_t freeBytes = FreeBytes();
            const char* target = cmd["target"] | "";
            // With a card the card copy is the master (SdImport copies it to flash on boot).
            uploadTarget = !strcmp(target, "animation") ? (card ? "/prototracer/animation.json" : "/example_animation.json")
                         : !strcmp(target, "face") ? (card ? "/prototracer/face.json" : "/universal_face.json") : nullptr;
            if (uploadTarget && card) Store().mkdir("/prototracer");
            ok = uploadTarget ? (size >= 2 && size <= 2 * MaxFlashFile && freeBytes > size + 32768)
                              : (slot < SlotCount() && size >= 17 && size <= MaxFileBytes() && freeBytes > size + 32768);
            error = "space_or_size";
            if (ok) {
                Store().mkdir("/media"); upload = Store().open("/media/.upload", "w"); ok = bool(upload);
                if (ok) { uploadSlot = slot; uploadSize = size; uploadOffset = 0; uploadHash = 2166136261u;
                    expectedHash = cmd["hash"] | 0u; uploadTouched = now; }
                if (ok) {
                    const char* name = cmd["name"] | "";
                    const size_t nameBytes = strlen(name);
                    uploadName[0] = 0;
                    if (nameBytes <= 96) memcpy(uploadName, name, nameBytes + 1);
                }
                if (ok) { portENTER_CRITICAL(&mux); acceptedKind = 2; portEXIT_CRITICAL(&mux); }
            }
        } else if (ok && op == "media.upload.end") {
            ok = upload && uploadOffset == uploadSize && uploadHash == expectedHash;
            if (upload) upload.close();
            File check = Store().open("/media/.upload", "r");
            if (ok && uploadTarget) { int c = check ? check.read() : -1; while (c == ' ' || c == '\n' || c == '\r' || c == '\t' || c == 0xEF || c == 0xBB || c == 0xBF) c = check.read(); ok = c == '{'; }
            else if (ok) ok = check && Validate(check);
            check.close(); error = "upload_invalid";
            if (ok && uploadTarget) {
                Store().remove(uploadTarget);
                ok = Store().rename("/media/.upload", uploadTarget);
                response["target"] = uploadTarget;
            } else if (ok) {
                if (mode == Mode::File && selectedSlot == int(uploadSlot)) Stop();
                // LittleFS rename replaces an existing file atomically.
                ok = Store().rename("/media/.upload", Path(uploadSlot));
                if (ok) {
                    File label = Store().open(NamePath(uploadSlot), "w");
                    if (label) label.write(reinterpret_cast<const uint8_t*>(uploadName), strlen(uploadName));
                }
            }
            if (!ok) Store().remove("/media/.upload");
            uploadSize = uploadOffset = 0; uploadTarget = nullptr; Stop();
        } else if (ok && op == "media.upload.cancel") { AbortUpload(); Stop(); }
        else if (op != "media.list" && op != "media.status") ok = false;
        if (!ok) response["error"] = packet ? error : "psram_unavailable";
        response["ok"] = ok;
        response["mode"] = ModeName(); response["chunk_bytes"] = chunkBytes;
        response["frames"] = framesShown; response["free_bytes"] = double(FreeBytes());
        response["max_file_bytes"] = MaxFileBytes(); response["slots"] = SlotCount(); response["card"] = OnCard();
        if (op == "media.list") {
            JsonArray clips = response.createNestedArray("clips");
            for (unsigned i = 0; i < SlotCount(); ++i) {
                File f = Store().open(Path(i), "r");
                if (f) {
                    JsonObject c = clips.createNestedObject(); c["slot"] = i; c["bytes"] = f.size();
                    File label = Store().open(NamePath(i), "r");
                    if (label && label.size() <= 96) c["name"] = label.readString();
                }
            }
            JsonArray defaults = response.createNestedArray("builtins");
            for (const auto& c : BuiltinMedia::Clips) defaults.add(c.name);
        }
        String result; serializeJson(response, result); if (reply) reply(result);
    }
    reply = bleReply;
    bool ready;
    portENTER_CRITICAL(&mux); ready = packetReady; portEXIT_CRITICAL(&mux);
    if (ready) {
        const uint32_t id = packetId;
        bool ok = false;
        if (packetKind == 1 && mode == Mode::Stream && !upload && packetSize >= 6) {
            const size_t n = packetSize - 4;
            const uint32_t hash = MediaCodec::U32(packet + n);
            ok = MediaCodec::Hash(packet, n) == hash;
            if (ok && packet[0] == MediaCodec::DeltaCode) {
                ok = n >= 6 && streamHash && MediaCodec::U32(packet + 1) == streamHash;
                if (ok) {
                    memcpy(scratch, front, MediaCodec::Pixels * sizeof(ProtoRGBColor));
                    ok = MediaCodec::DecodeDelta(packet, n, scratch);
                }
            } else if (ok) ok = MediaCodec::Decode(packet, n, scratch);
            if (ok) { PublishFrame(); lastStreamMs = now; streamHash = hash; }
        } else if (packetKind == 2 && upload && packetSize <= 4096 && packetSize <= uploadSize - uploadOffset) {
            ok = upload.write(packet, packetSize) == packetSize;
            if (ok) { uploadHash = MediaCodec::Hash(packet, packetSize, uploadHash); uploadOffset += packetSize; uploadTouched = now; }
            else AbortUpload();
        }
        String result = String("{\"op\":\"media.ack\",\"id\":") + id + ",\"ok\":" + (ok ? "true" : "false") + ",\"offset\":" + uploadOffset + "}";
        const Reply ackReply = (packetFromPi && piReply) ? piReply : reply;
        ResetPacket(); if (ackReply) ackReply(result);
    }
    // Playback never shares packet scratch with an upload/transfer.
    if (!upload) {
        portENTER_CRITICAL(&mux); ready = packetOffset != 0; portEXIT_CRITICAL(&mux);
        if (!ready) TickPlayback(now);
    }
}
}
