// Generic Bluetooth (BLE HID) remote / gamepad support.
//
// Runs as a BLE *client* next to the web-app BLE server: scans for anything that
// advertises the HID service (0x1812), connects, bonds, and listens to every HID
// input report. Known report shapes are mapped to actions; anything else falls back
// to "any button = next expression". Every report is printed on the serial console
// as "[REMOTE] ..." so a specific controller's buttons can be mapped later.
//
// Every controller is reduced to six buttons (Up, Down, Left, Right, Ok, Back), like
// proto-panda's keybinds; the OLED menu decides what each one does on each screen.
//   BLE-M3: swipes = directions, centre tap = Ok, photo button = Back
//   keyboard arrows, Enter = Ok, Esc/Backspace = Back
//   media next/prev track and volume up/down = Right/Left, play/pause = Ok
#pragma once

#include <Arduino.h>
#include <BLEDevice.h>
#include <host/ble_hs.h>
#include <host/ble_gap.h>
#include <host/ble_gatt.h>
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
#define BLE_REMOTE_MIN_INTERNAL_BLOCK 5000
#endif

#ifndef BLE_REMOTE_ENABLED
#define BLE_REMOTE_ENABLED 0
#endif

class BleRemote
{
public:
    enum Action : uint8_t { None = 0, Up, Down, Left, Right, Ok, Back };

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

    // Call from loop(): hands queued button presses to the caller on the main core.
    template <typename HandlerFn>
    static void Update(HandlerFn handler)
    {
        Action a;
        while ((a = Pop()) != None) handler(a);
    }

    static const char *ActionName(Action a)
    {
        static const char *const names[] = {"none", "up", "down", "left", "right", "ok", "back"};
        return a <= Back ? names[a] : "?";
    }

    static bool Connected() { return connected_; }

private:
    static size_t LargestInternal() { return heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT); }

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
            if (hid)
                Serial.printf("[REMOTE] seen '%s' appearance=0x%04X hid=%d\n", dev.getName().c_str(), app, hid ? 1 : 0);
            if (!hid || target_ != nullptr) return;
            Serial.printf("[REMOTE] found HID device '%s' %s\n", dev.getName().c_str(), dev.getAddress().toString().c_str());
            target_ = new BLEAdvertisedDevice(dev);
            BLEDevice::getScan()->stop();
        }
    };

    // ── Raw NimBLE GATT client ──
    // The Arduino BLE wrapper builds a C++ object (with FreeRTOS semaphores in internal RAM)
    // for every characteristic and descriptor it discovers: ~2.5 KB per HID report, which
    // used up the last of the internal RAM. This client keeps only a few handles.
    static inline const ble_uuid16_t kUuidHid = {{BLE_UUID_TYPE_16}, 0x1812};
    static inline const ble_uuid16_t kUuidReport = {{BLE_UUID_TYPE_16}, 0x2A4D};
    static inline const ble_uuid16_t kUuidCccd = {{BLE_UUID_TYPE_16}, 0x2902};
    struct ReportChr { uint16_t def, val, end, cccd; };
    static constexpr int kMaxReports = 8;
    static inline ReportChr reports_[kMaxReports];
    static inline int reportCount_ = 0;
    static inline int subIndex_ = 0;
    static inline uint16_t conn_ = BLE_HS_CONN_HANDLE_NONE;
    static inline uint16_t svcStart_ = 0, svcEnd_ = 0;
    static inline bool securing_ = false, secured_ = false;
    static inline volatile bool busy_ = false;

    static void Task(void *)
    {
        BLEScan *scan = BLEDevice::getScan();
        scan->setAdvertisedDeviceCallbacks(new ScanCallbacks());
        scan->setActiveScan(true);  // many remotes only send their name / HID UUID in the scan response
        scan->setInterval(160);
        scan->setWindow(80);
        vTaskDelay(pdMS_TO_TICKS(BLE_REMOTE_START_DELAY_MS));
        for (;;)
        {
            if (connected_ || busy_)
            {
                vTaskDelay(pdMS_TO_TICKS(500));
                continue;
            }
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
                ble_addr_t peer;
                memcpy(peer.val, target_->getAddress().getNative(), 6);
                peer.type = target_->getAddressType();
                delete target_;
                target_ = nullptr;
                busy_ = true;
                secured_ = securing_ = false;
                Serial.printf("[REMOTE] connecting, block=%u\n", (unsigned)LargestInternal());
                const int rc = ble_gap_connect(BLE_OWN_ADDR_PUBLIC, &peer, 8000, nullptr, OnGapEvent, nullptr);
                if (rc != 0)
                {
                    Serial.printf("[REMOTE] ble_gap_connect failed rc=%d\n", rc);
                    busy_ = false;
                }
                // Give up on a connection attempt that stalls in discovery.
                for (int i = 0; i < 300 && busy_; ++i) vTaskDelay(pdMS_TO_TICKS(100));
                if (busy_)
                {
                    Serial.println("[REMOTE] setup timed out");
                    if (conn_ != BLE_HS_CONN_HANDLE_NONE) ble_gap_terminate(conn_, BLE_ERR_REM_USER_CONN_TERM);
                    busy_ = false;
                }
            }
            vTaskDelay(pdMS_TO_TICKS(connected_ ? 100 : 3000));
        }
    }

    static void Fail(const char *what, int rc)
    {
        Serial.printf("[REMOTE] %s failed rc=%d; disconnecting\n", what, rc);
        if (conn_ != BLE_HS_CONN_HANDLE_NONE) ble_gap_terminate(conn_, BLE_ERR_REM_USER_CONN_TERM);
    }

    static int OnGapEvent(struct ble_gap_event *event, void *)
    {
        switch (event->type)
        {
        case BLE_GAP_EVENT_CONNECT:
            if (event->connect.status != 0)
            {
                Serial.printf("[REMOTE] connect failed status=%d\n", event->connect.status);
                busy_ = false;
                return 0;
            }
            conn_ = event->connect.conn_handle;
            reportCount_ = 0;
            svcStart_ = svcEnd_ = 0;
            Serial.printf("[REMOTE] link up, block=%u\n", (unsigned)LargestInternal());
            {
                const int rc = ble_gattc_disc_svc_by_uuid(conn_, &kUuidHid.u, OnSvc, nullptr);
                if (rc) Fail("service discovery", rc);
            }
            return 0;
        case BLE_GAP_EVENT_DISCONNECT:
            Serial.printf("[REMOTE] disconnected reason=%d\n", event->disconnect.reason);
            conn_ = BLE_HS_CONN_HANDLE_NONE;
            connected_ = false;
            busy_ = false;
            return 0;
        case BLE_GAP_EVENT_ENC_CHANGE:
            Serial.printf("[REMOTE] encryption status=%d\n", event->enc_change.status);
            securing_ = false;
            secured_ = event->enc_change.status == 0;
            if (secured_ && !connected_) SubscribeNext();   // retry the write that needed encryption
            return 0;
        case BLE_GAP_EVENT_REPEAT_PAIRING:
        {
            // The remote forgot us: drop the old bond and pair again.
            struct ble_gap_conn_desc desc;
            if (ble_gap_conn_find(event->repeat_pairing.conn_handle, &desc) == 0) ble_store_util_delete_peer(&desc.peer_id_addr);
            return BLE_GAP_REPEAT_PAIRING_RETRY;
        }
        case BLE_GAP_EVENT_NOTIFY_RX:
        {
            uint8_t buf[32];
            uint16_t len = 0;
            ble_hs_mbuf_to_flat(event->notify_rx.om, buf, sizeof(buf), &len);
            OnReport(event->notify_rx.attr_handle, buf, len);
            return 0;
        }
        default:
            return 0;
        }
    }

    static int OnSvc(uint16_t, const struct ble_gatt_error *error, const struct ble_gatt_svc *svc, void *)
    {
        if (error->status == 0 && svc)
        {
            svcStart_ = svc->start_handle;
            svcEnd_ = svc->end_handle;
            return 0;
        }
        if (error->status != BLE_HS_EDONE) { Fail("service discovery", error->status); return 0; }
        if (svcStart_ == 0) { Fail("no HID service", 0); return 0; }
        Serial.printf("[REMOTE] HID service %u-%u, block=%u\n", svcStart_, svcEnd_, (unsigned)LargestInternal());
        const int rc = ble_gattc_disc_all_chrs(conn_, svcStart_, svcEnd_, OnChr, nullptr);
        if (rc) Fail("characteristic discovery", rc);
        return 0;
    }

    static int OnChr(uint16_t, const struct ble_gatt_error *error, const struct ble_gatt_chr *chr, void *)
    {
        if (error->status == 0 && chr)
        {
            // Close the previous characteristic's range at this declaration.
            if (reportCount_ > 0 && reports_[reportCount_ - 1].end == 0) reports_[reportCount_ - 1].end = chr->def_handle - 1;
            if (ble_uuid_cmp(&chr->uuid.u, &kUuidReport.u) == 0 && (chr->properties & BLE_GATT_CHR_PROP_NOTIFY) &&
                reportCount_ < kMaxReports)
            {
                reports_[reportCount_++] = {chr->def_handle, chr->val_handle, 0, 0};
            }
            return 0;
        }
        if (error->status != BLE_HS_EDONE) { Fail("characteristic discovery", error->status); return 0; }
        if (reportCount_ > 0 && reports_[reportCount_ - 1].end == 0) reports_[reportCount_ - 1].end = svcEnd_;
        Serial.printf("[REMOTE] %d input report(s)\n", reportCount_);
        if (reportCount_ == 0) { Fail("no input reports", 0); return 0; }
        subIndex_ = 0;
        SubscribeNext();
        return 0;
    }

    // Find the CCCD of reports_[subIndex_] (if not found yet), then enable notifications on it.
    static void SubscribeNext()
    {
        if (subIndex_ >= reportCount_)
        {
            connected_ = true;
            busy_ = false;
            Serial.printf("[REMOTE] connected, %d report(s), block=%u\n", reportCount_, (unsigned)LargestInternal());
            return;
        }
        ReportChr &r = reports_[subIndex_];
        int rc;
        if (r.cccd == 0 && r.end > r.val)
            rc = ble_gattc_disc_all_dscs(conn_, r.val, r.end, OnDsc, nullptr);
        else
        {
            if (r.cccd == 0) r.cccd = r.val + 1;
            static const uint8_t enable[2] = {0x01, 0x00};
            rc = ble_gattc_write_flat(conn_, r.cccd, enable, sizeof(enable), OnCccdWritten, nullptr);
        }
        if (rc) Fail("subscribe", rc);
    }

    static int OnDsc(uint16_t, const struct ble_gatt_error *error, uint16_t, const struct ble_gatt_dsc *dsc, void *)
    {
        ReportChr &r = reports_[subIndex_];
        if (error->status == 0 && dsc)
        {
            if (ble_uuid_cmp(&dsc->uuid.u, &kUuidCccd.u) == 0) r.cccd = dsc->handle;
            return 0;
        }
        if (r.cccd == 0) r.cccd = r.val + 1;
        SubscribeNext();   // now writes the CCCD
        return 0;
    }

    static int OnCccdWritten(uint16_t, const struct ble_gatt_error *error, struct ble_gatt_attr *, void *)
    {
        const int st = error->status;
        if (st == BLE_HS_ATT_ERR(BLE_ATT_ERR_INSUFFICIENT_AUTHEN) || st == BLE_HS_ATT_ERR(BLE_ATT_ERR_INSUFFICIENT_ENC))
        {
            if (!secured_ && !securing_)
            {
                Serial.println("[REMOTE] remote wants pairing; starting it");
                securing_ = true;
                const int rc = ble_gap_security_initiate(conn_);
                if (rc) Fail("pairing", rc);
            }
            return 0;   // ENC_CHANGE retries this report
        }
        if (st != 0) Serial.printf("[REMOTE] report %d subscribe error %d (skipped)\n", subIndex_ + 1, st);
        ++subIndex_;
        SubscribeNext();
        return 0;
    }

    static void OnReport(uint16_t handle, const uint8_t *data, size_t len)
    {
        Serial.printf("[REMOTE] h=%u len=%u:", handle, (unsigned)len);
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
        static uint16_t lastHandle[kMaxReports] = {};
        static bool lastIdle[kMaxReports] = {};
        int slot = 0;
        while (slot < kMaxReports - 1 && lastHandle[slot] != handle && lastHandle[slot] != 0) ++slot;
        if (lastHandle[slot] != handle) { lastHandle[slot] = handle; lastIdle[slot] = true; }
        bool nowIdle = true;
        for (size_t i = 0; i < len; ++i) if (data[i]) { nowIdle = false; break; }
        const bool wasIdle = lastIdle[slot];
        lastIdle[slot] = nowIdle;
        if (nowIdle || !wasIdle) return;

        Push(Classify(data, len));
    }

    static void HandleSwipeReport(const uint8_t *d)
    {
        static bool active = false;
        static int16_t x0 = 0, y0 = 0, x1 = 0, y1 = 0;
        static uint32_t lastMs = 0;
        const uint32_t now = millis();
        if (active && now - lastMs > 250) active = false;   // lost the release frame: start fresh
        lastMs = now;
        const uint8_t state = d[0];
        const int16_t x = static_cast<int16_t>((d[1] | (d[2] << 8)) & 0x0FFF);
        const int16_t y = static_cast<int16_t>((d[3] | (d[4] << 8)) & 0x0FFF);
        if (state == 0x04)
        {
            active = false;
            Push(Ok);            // centre tap
            return;
        }
        if (state == 0x06)
        {
            active = false;      // photo button (it also sends consumer usage 0x0002; Push() drops the repeat)
            Push(Back);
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
        if (abs(dx) > abs(dy)) Push(dx > 0 ? Left : Right);   // X up = "left", X down = "right"
        else Push(dy > 0 ? Up : Down);                         // Y up = "up", Y down = "down"
    }

    static Action Classify(const uint8_t *d, size_t len)
    {
        // Consumer control: one 16-bit usage.
        if (len == 2 || len == 3)
        {
            const uint16_t u = d[0] | (d[1] << 8);
            switch (u)
            {
            case 0x00E9: case 0x00B5: return Right;   // volume up, next track
            case 0x00EA: case 0x00B6: return Left;    // volume down, previous track
            case 0x00CD: case 0x00B0: return Ok;      // play/pause
            case 0x0001: return Ok;                   // BLE-M3 usage 1
            case 0x0002: return Back;                 // BLE-M3 photo button
            case 0x0000: return None;                 // release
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
                case 0x4F: return Right;   // right arrow
                case 0x50: return Left;    // left arrow
                case 0x52: return Up;      // up arrow
                case 0x51: return Down;    // down arrow
                case 0x28: case 0x58: return Ok;     // enter, keypad enter
                case 0x29: case 0x2A: return Back;   // escape, backspace
                default: break;
                }
            }
        }
        return Right;  // unknown controller: any button steps forward
    }

    static void Push(Action a)
    {
        if (a == None) return;
        // One physical BLE-M3 press can arrive as two reports (pointer + consumer): drop the twin.
        static Action lastA = None;
        static uint32_t lastMs = 0;
        const uint32_t now = millis();
        if ((a == Ok || a == Back) && a == lastA && now - lastMs < 300) return;
        lastA = a;
        lastMs = now;
        Serial.printf("[REMOTE] button %s\n", ActionName(a));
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
};
