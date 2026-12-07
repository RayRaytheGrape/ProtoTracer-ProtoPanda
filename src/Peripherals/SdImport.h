// Copy face / animation files from the micro SD card into LittleFS at boot.
//
// Put files in a folder called "prototracer" on the card:
//   /prototracer/animation.json  -> becomes the animation config (/example_animation.json)
//   /prototracer/face.json       -> becomes the face model (/universal_face.json)
// A file is copied only when its size or content differs from what is already on the chip,
// so editing on the SD card and rebooting is enough; no reflashing. The SD card is unmounted
// again before rendering starts, so it costs no RAM while running.
#pragma once

#include <Arduino.h>
#include <LittleFS.h>
#include "../BoardPins.h"

#if defined(SD_PIN_CLK) && defined(SD_PIN_CMD) && defined(SD_PIN_D0)
#include <SD_MMC.h>

namespace SdImport
{
    inline bool SameFile(File &a, File &b)
    {
        if (a.size() != b.size()) return false;
        uint8_t ba[256], bb[256];
        while (a.available())
        {
            const size_t na = a.read(ba, sizeof(ba));
            const size_t nb = b.read(bb, sizeof(bb));
            if (na != nb || memcmp(ba, bb, na) != 0) return false;
        }
        return true;
    }

    inline void CopyIfChanged(const char *sdPath, const char *fsPath)
    {
        File src = SD_MMC.open(sdPath, "r");
        if (!src) return;
        {
            File cur = LittleFS.open(fsPath, "r");
            if (cur)
            {
                const bool same = SameFile(src, cur);
                cur.close();
                if (same)
                {
                    Serial.printf("[SD] %s unchanged\n", sdPath);
                    src.close();
                    return;
                }
            }
            src.seek(0);
        }
        // Write to a temp file first so a pulled card can't leave a half-written config.
        String tmp = String(fsPath) + ".tmp";
        File dst = LittleFS.open(tmp, "w");
        if (!dst)
        {
            Serial.printf("[SD] cannot write %s\n", tmp.c_str());
            src.close();
            return;
        }
        uint8_t buf[512];
        size_t total = 0;
        while (src.available())
        {
            const size_t n = src.read(buf, sizeof(buf));
            if (dst.write(buf, n) != n)
            {
                Serial.println("[SD] write failed (chip storage full?)");
                dst.close();
                src.close();
                LittleFS.remove(tmp);
                return;
            }
            total += n;
        }
        dst.close();
        src.close();
        LittleFS.remove(fsPath);
        LittleFS.rename(tmp, fsPath);
        Serial.printf("[SD] copied %s -> %s (%u bytes)\n", sdPath, fsPath, (unsigned)total);
    }

    // Call after LittleFS is mounted and before the animation config is loaded.
    inline void Run()
    {
        SD_MMC.setPins(SD_PIN_CLK, SD_PIN_CMD, SD_PIN_D0);
        if (!SD_MMC.begin("/sdcard", true /* 1-bit mode */))
        {
            Serial.println("[SD] no card (or not readable); using files on the chip");
            return;
        }
        Serial.println("[SD] card mounted");
        CopyIfChanged("/prototracer/animation.json", "/example_animation.json");
        CopyIfChanged("/prototracer/face.json", "/universal_face.json");
        SD_MMC.end();
    }
}

#else

namespace SdImport
{
    inline void Run() {}
}

#endif
