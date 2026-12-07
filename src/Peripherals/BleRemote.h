// Generic Bluetooth (BLE HID) remote / gamepad support.
//
// Runs as a BLE *client* next to the web-app BLE server: scans for anything that
// advertises the HID service (0x1812), connects, bonds, and listens to every HID
// input report. Known report shapes are mapped to actions; anything else falls back
// to "any button = next expression". Every report is printed on the serial console
// as "[REMOTE] ..." so a specific controller's buttons can be mapped later.
//
// Default mapping
//   keyboard arrows right/left, media next/prev track, volume up/down -> next / previous expression
//   keyboard up/down                                                  -> brightness up / down
//   Enter, play/pause                                                 -> next LED strip mode
#pragma once

#include <Arduino.h>
#include <BLEDevice.h>
#include <BLEClient.h>
#include <BLEScan.h>
#include <BLESecurity.h>
#include <atomic>
#include <map>
#include <esp_heap_caps.h>
#include "../BoardPins.h"
#include "LedStrips.h"

#ifndef BLE_REMOTE_START_DELAY_MS
#define BLE_REMOTE_START_DELAY_MS 15000
#endif
#ifndef BLE_REMOTE_MIN_INTERNAL_BLOCK
#define BLE_REMOTE_MIN_INTERNAL_BLOCK 12000
#endif

#ifndef BLE_REMOTE_ENABLED
#define BLE_REMOTE_ENABLED 0
#endif

class BleRemote
{
public:
    enum Action : uint8_t { None = 0, NextFace, PrevFace, BrightUp, BrightDown, NextLedMode };

    // Call once after BLEDevice::init() (the menu's BLE server setup).
    static void Begin()
    {
#if BLE_REMOTE_ENABLED
        if (started_) return;
        started_ = true;
        BLESecurity *sec = new BLESecurity();
        sec->setAuthenticationMode(true, false, false);  // bond, no MITM, legacy pairing (LE Secure Connections ECDH needs ~20 KB RAM we do not have)
        sec->setCapability(ESP_IO_CAP_NONE);
        sec->setInitEncryptionKey(ESP_BLE_ENC_KEY_MASK | ESP_BLE_ID_KEY_MASK);
        sec->setRespEncryptionKey(ESP_BLE_ENC_KEY_MASK | ESP_BLE_ID_KEY_MASK);
        xTaskCreatePinnedToCore(Task, "bleRemote", 8192, nullptr, 1, nullptr, 1);
#endif
    }

    // Call from loop(): applies queued button presses on the main core.
    // stepFace(delta) and stepBrightness(delta) are supplied by the caller (Menu helpers).
    template <typename StepFaceFn, typename StepBrightFn>
    static void Update(StepFaceFn stepFace, StepBrightFn stepBrightness)
    {
        Action a;
        while ((a = Pop()) != None)
        {
            switch (a)
            {
            case NextFace: stepFace(1); break;
            case PrevFace: stepFace(-1); break;
            case BrightUp: stepBrightness(25); break;
            case BrightDown: stepBrightness(-25); break;
            case NextLedMode: LedStrips::NextMode(); break;
            default: break;
            }
        }
    }

    static bool Connected() { return connected_; }

private:
    class ScanCallbacks : public BLEAdvertisedDeviceCallbacks
    {
        void onResult(BLEAdvertisedDevice dev) override
        {
            const uint16_t app = dev.getAppearance();
            String name = dev.getName();
            name.toLowerCase();
            const bool knownName = name.indexOf("ble-m3") >= 0 || name.indexOf("beauty") >= 0 ||
                                   name.indexOf("remote") >= 0 || name.indexOf("gamepad") >= 0 ||
                                   name.indexOf("controller") >= 0 || name.indexOf("shutter") >= 0;
            const bool hid = (dev.haveServiceUUID() && dev.isAdvertisingService(BLEUUID((uint16_t)0x1812))) ||
                             (app >= 0x03C0 && app <= 0x03CF) || knownName;
            if (dev.getName().length() > 0)
                Serial.printf("[REMOTE] seen '%s' appearance=0x%04X hid=%d\n", dev.getName().c_str(), app, hid ? 1 : 0);
            if (!hid || target_ != nullptr) return;
            Serial.printf("[REMOTE] found HID device '%s' %s\n", dev.getName().c_str(), dev.getAddress().toString().c_str());
            target_ = new BLEAdvertisedDevice(dev);
            BLEDevice::getScan()->stop();
        }
    };

    class ClientCallbacks : public BLEClientCallbacks
    {
        void onConnect(BLEClient *) override {}
        void onDisconnect(BLEClient *) override
        {
            connected_ = false;
            Serial.println("[REMOTE] disconnected");
        }
    };

    static size_t LargestInternal() { return heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT); }

    static void Task(void *)
    {
        // Let the face, panel driver and web-app BLE server settle before scanning.
        vTaskDelay(pdMS_TO_TICKS(BLE_REMOTE_START_DELAY_MS));
        BLEScan *scan = BLEDevice::getScan();
        scan->setAdvertisedDeviceCallbacks(new ScanCallbacks());
        scan->setActiveScan(true);  // many remotes only send their name / HID UUID in the scan response
        scan->setInterval(160);
        scan->setWindow(80);
        for (;;)
        {
            if (!connected_)
            {
                if (LargestInternal() < BLE_REMOTE_MIN_INTERNAL_BLOCK)
                {
                    Serial.printf("[REMOTE] low internal RAM (largest block %u), not scanning\n", (unsigned)LargestInternal());
                    vTaskDelay(pdMS_TO_TICKS(10000));
                    continue;
                }
                if (target_ == nullptr)
                {
                    Serial.printf("[REMOTE] scanning, largest internal block %u\n", (unsigned)LargestInternal());
                    scan->start(5, false);   // blocking 5 s scan
                    scan->clearResults();
                }
                if (target_ != nullptr)
                {
                    ConnectTo(target_);
                    delete target_;
                    target_ = nullptr;
                }
                vTaskDelay(pdMS_TO_TICKS(connected_ ? 100 : 3000));
            }
            else
            {
                vTaskDelay(pdMS_TO_TICKS(500));
            }
        }
    }

    static void ConnectTo(BLEAdvertisedDevice *dev)
    {
        if (client_ == nullptr)
        {
            client_ = BLEDevice::createClient();
            client_->setClientCallbacks(new ClientCallbacks());
        }
        Serial.printf("[REMOTE] connecting, block=%u\n", (unsigned)LargestInternal());
        if (!client_->connect(dev))
        {
            Serial.println("[REMOTE] connect failed");
            return;
        }
        Serial.printf("[REMOTE] link up, block=%u\n", (unsigned)LargestInternal());
        // No explicit secureConnection(): the stack pairs on demand if the remote asks for it.
        BLERemoteService *hid = client_->getService(BLEUUID((uint16_t)0x1812));
        if (hid == nullptr)
        {
            Serial.println("[REMOTE] no HID service; disconnecting");
            client_->disconnect();
            return;
        }
        Serial.printf("[REMOTE] HID service found, block=%u\n", (unsigned)LargestInternal());
        int subscribed = 0;
        auto *chars = hid->getCharacteristicsByHandle();
        for (auto &kv : *chars)
        {
            BLERemoteCharacteristic *c = kv.second;
            if (c->getUUID().equals(BLEUUID((uint16_t)0x2A4D)) && c->canNotify())
            {
                c->registerForNotify(OnReport);
                ++subscribed;
                Serial.printf("[REMOTE] subscribed report %d, block=%u\n", subscribed, (unsigned)LargestInternal());
            }
        }
        connected_ = subscribed > 0;
        Serial.printf("[REMOTE] connected, %d input report(s), largest internal block %u\n", subscribed, (unsigned)LargestInternal());
        if (!connected_) client_->disconnect();
    }

    static void OnReport(BLERemoteCharacteristic *c, uint8_t *data, size_t len, bool)
    {
        Serial.printf("[REMOTE] h=%u len=%u:", c->getHandle(), (unsigned)len);
        for (size_t i = 0; i < len && i < 16; ++i) Serial.printf(" %02X", data[i]);
        Serial.println();

        // BLE-M3 style touch remotes send 5-byte pointer reports: [state, X lo, X hi, Y lo, Y hi].
        // A swipe is a run of non-zero states ended by state 0; state 4 is a tap, state 6 cancels.
        if (len == 5)
        {
            HandleSwipeReport(data);
            return;
        }

        // Only act on a press: the report was idle (all zero) last time and is not now.
        auto &last = lastReport_[c->getHandle()];
        bool nowIdle = true;
        for (size_t i = 0; i < len; ++i) if (data[i]) { nowIdle = false; break; }
        const bool wasIdle = last.empty() || last == std::string(last.size(), '\0');
        last.assign(reinterpret_cast<const char *>(data), len);
        if (nowIdle || !wasIdle) return;

        Push(Classify(data, len));
    }

    static void HandleSwipeReport(const uint8_t *d)
    {
        static bool active = false;
        static int16_t x0 = 0, y0 = 0, x1 = 0, y1 = 0;
        const uint8_t state = d[0];
        const int16_t x = static_cast<int16_t>((d[1] | (d[2] << 8)) & 0x0FFF);
        const int16_t y = static_cast<int16_t>((d[3] | (d[4] << 8)) & 0x0FFF);
        if (state == 0x04)
        {
            active = false;
            Push(NextLedMode);   // tap
            return;
        }
        if (state == 0x06)
        {
            active = false;      // button press frame, not a swipe
            return;
        }
        if (state != 0)
        {
            if (!active) { active = true; x0 = x; y0 = y; }
            x1 = x; y1 = y;      // last real sample (the release frame carries junk coordinates)
            return;
        }
        if (!active) return;
        active = false;
        const int dx = x1 - x0, dy = y1 - y0;
        if (abs(dx) < 150 && abs(dy) < 150) return;   // too short to be a swipe
        // Directions match proto-panda's BLE-M3 driver (the remote is held sideways).
        if (abs(dx) > abs(dy)) Push(dx > 0 ? PrevFace : NextFace);   // X up = "left", X down = "right"
        else Push(dy > 0 ? BrightUp : BrightDown);                    // Y up = "up", Y down = "down"
    }

    static Action Classify(const uint8_t *d, size_t len)
    {
        // Consumer control: one 16-bit usage.
        if (len == 2 || len == 3)
        {
            const uint16_t u = d[0] | (d[1] << 8);
            switch (u)
            {
            case 0x00E9: case 0x00B5: return NextFace;   // volume up, next track
            case 0x00EA: case 0x00B6: return PrevFace;   // volume down, previous track
            case 0x00CD: case 0x00B0: return NextLedMode; // play/pause
            case 0x0001: return NextLedMode;              // BLE-M3 button A
            case 0x0002: return NextFace;                 // BLE-M3 button B
            default: break;
            }
        }
        // Boot keyboard: [modifiers, reserved, key1..key6].
        if (len == 8)
        {
            for (int i = 2; i < 8; ++i)
            {
                switch (d[i])
                {
                case 0x4F: return NextFace;     // right arrow
                case 0x50: return PrevFace;     // left arrow
                case 0x52: return BrightUp;     // up arrow
                case 0x51: return BrightDown;   // down arrow
                case 0x28: return NextLedMode;  // enter
                default: break;
                }
            }
        }
        return NextFace;  // unknown controller: any button cycles expressions
    }

    static void Push(Action a)
    {
        const uint8_t h = head_.load();
        const uint8_t n = (h + 1) % kQueue;
        if (n == tail_.load()) return;  // full, drop
        queue_[h] = a;
        head_.store(n);
    }

    static Action Pop()
    {
        const uint8_t t = tail_.load();
        if (t == head_.load()) return None;
        const Action a = queue_[t];
        tail_.store((t + 1) % kQueue);
        return a;
    }

    static constexpr uint8_t kQueue = 16;
    static inline Action queue_[kQueue] = {};
    static inline std::atomic<uint8_t> head_{0};
    static inline std::atomic<uint8_t> tail_{0};
    static inline bool started_ = false;
    static inline volatile bool connected_ = false;
    static inline BLEAdvertisedDevice *volatile target_ = nullptr;
    static inline BLEClient *client_ = nullptr;
    static inline std::map<uint16_t, std::string> lastReport_;
};
