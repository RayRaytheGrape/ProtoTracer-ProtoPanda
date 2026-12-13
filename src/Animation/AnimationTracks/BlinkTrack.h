#pragma once

#include "AnimationTrack.h"
#include <esp_random.h>

template<size_t parameters>
class BlinkTrack : public AnimationTrack<parameters, 10>{
private:
    void AddKeyFrames(){
        this->track.AddKeyFrame(0.0f, 0.0f);
        this->track.AddKeyFrame(2.75f, 0.0f);
        this->track.AddKeyFrame(3.0f, 1.0f);
        this->track.AddKeyFrame(3.25f, 0.0f);
        this->track.AddKeyFrame(9.75f, 0.0f);
        this->track.AddKeyFrame(10.0f, 1.0f);
        this->track.AddKeyFrame(10.25f, 0.0f);
        this->track.AddKeyFrame(10.75f, 0.0f);
        this->track.AddKeyFrame(11.0f, 1.0f);
        this->track.AddKeyFrame(11.25f, 0.0f);
        this->track.AddKeyFrame(15.0f, 0.0f);
    }

public:
    BlinkTrack(){
        AddKeyFrames();
    }

};

// Blinks at random: every 2-7 s, a quarter-second blink, sometimes a double blink.
// Same interface as BlinkTrack (AddParameter / Update) so it can be swapped in.
template<size_t parameters>
class RandomBlinkTrack{
private:
    float* params[parameters] = {};
    size_t count = 0;
    uint32_t nextBlinkMs = 2000;
    uint32_t blinkStartMs = 0;
    bool blinking = false;
    bool doublePending = false;
    static constexpr uint32_t kBlinkMs = 250;

    static uint32_t RandomRange(uint32_t lo, uint32_t hi){ return lo + (esp_random() % (hi - lo + 1)); }

public:
    void AddParameter(float* parameter){
        if (count < parameters) params[count++] = parameter;
    }

    float Update(){
        const uint32_t now = millis();
        float value = 0.0f;
        if (!blinking && (int32_t)(now - nextBlinkMs) >= 0){
            blinking = true;
            blinkStartMs = now;
        }
        if (blinking){
            const uint32_t t = now - blinkStartMs;
            if (t >= kBlinkMs){
                blinking = false;
                if (doublePending){
                    doublePending = false;
                    nextBlinkMs = now + 120;                       // second half of a double blink
                } else {
                    doublePending = RandomRange(0, 99) < 20;       // 20% of blinks are doubles
                    nextBlinkMs = now + (doublePending ? 0 : RandomRange(2000, 7000));
                    if (doublePending) nextBlinkMs = now + 120;
                }
            } else {
                // close and open with a smooth curve: 0 -> 1 -> 0
                const float x = (float)t / (float)kBlinkMs;
                value = 0.5f - 0.5f * cosf(x * 6.2831853f);
            }
        }
        for (size_t i = 0; i < count; ++i) *params[i] = value;
        return value;
    }
};
    