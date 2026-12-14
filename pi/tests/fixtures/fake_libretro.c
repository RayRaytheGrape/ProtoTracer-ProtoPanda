/* A tiny fake libretro core for pi/tests/test_pigames.py (never shipped, never needs a ROM).
 *
 * Draws a 160x120 test picture: a background that changes colour every frame and a white 8x8
 * square moved by the d-pad. Pixel format from FAKE_CORE_FMT (0 = 0RGB1555, 1 = XRGB8888,
 * 2 = RGB565). Every 4th frame is a "dupe" (NULL data). Holding A writes to the battery save.
 * fake_report() describes what the frontend answered, for the test to check.
 *
 * Build: gcc -shared -fPIC -O2 -o fake_libretro.so fake_libretro.c
 *        cl /nologo /LD /O2 fake_libretro.c /Fe:fake_libretro.dll
 */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

struct retro_system_info { const char *library_name, *library_version, *valid_extensions; bool need_fullpath, block_extract; };
struct retro_game_geometry { unsigned base_width, base_height, max_width, max_height; float aspect_ratio; };
struct retro_system_timing { double fps, sample_rate; };
struct retro_system_av_info { struct retro_game_geometry geometry; struct retro_system_timing timing; };
struct retro_game_info { const char *path; const void *data; size_t size; const char *meta; };
struct retro_variable { const char *key; const char *value; };

typedef bool (*env_t)(unsigned, void *);
typedef void (*video_t)(const void *, unsigned, unsigned, size_t);
typedef void (*audio_t)(int16_t, int16_t);
typedef size_t (*audio_batch_t)(const int16_t *, size_t);
typedef void (*poll_t)(void);
typedef int16_t (*state_t)(unsigned, unsigned, unsigned, unsigned);

#define FW 160
#define FH 120

static env_t env_cb;
static video_t video_cb;
static audio_t audio_cb;
static audio_batch_t audio_batch_cb;
static poll_t poll_cb;
static state_t state_cb;

static int fmt = 2;
static int exit_at;          /* FAKE_CORE_EXIT: the process ends after 20 frames (a "crashing" core) */
static bool fmt_ok, dupe_ok, bitmasks;
static int var_ret = -1, var_null = -1;
static char sysdir[512], savedir[512], rompath[512];
static size_t rom_size;
static int got_data;
static unsigned frames, polls;
static int px = 76, py = 56;
static unsigned last_mask;
static uint8_t sram[8192];
static uint32_t pix[FW * FH];
static int16_t audio[2 * 800];
static char report[2048];

EXPORT unsigned retro_api_version(void) { return 1; }

EXPORT void retro_set_environment(env_t cb) {
    env_cb = cb;
    bool yes = false;
    dupe_ok = cb(3, &yes) && yes;                                  /* GET_CAN_DUPE */
    bool no_game = false;
    cb(18, &no_game);                                              /* SET_SUPPORT_NO_GAME */
}
EXPORT void retro_set_video_refresh(video_t cb) { video_cb = cb; }
EXPORT void retro_set_audio_sample(audio_t cb) { audio_cb = cb; }
EXPORT void retro_set_audio_sample_batch(audio_batch_t cb) { audio_batch_cb = cb; }
EXPORT void retro_set_input_poll(poll_t cb) { poll_cb = cb; }
EXPORT void retro_set_input_state(state_t cb) { state_cb = cb; }

EXPORT void retro_init(void) {
    const char *dir = NULL;
    const char *f = getenv("FAKE_CORE_FMT");
    if (f) fmt = atoi(f);
    exit_at = getenv("FAKE_CORE_EXIT") ? 20 : 0;
    if (env_cb(9, &dir) && dir) snprintf(sysdir, sizeof sysdir, "%s", dir);    /* GET_SYSTEM_DIRECTORY */
    dir = NULL;
    if (env_cb(31, &dir) && dir) snprintf(savedir, sizeof savedir, "%s", dir); /* GET_SAVE_DIRECTORY */
    int want = fmt;
    fmt_ok = env_cb(10, &want);                                     /* SET_PIXEL_FORMAT */
    struct retro_variable v = { "fake_option", (const char *)1 };
    var_ret = env_cb(15, &v);                                       /* GET_VARIABLE */
    var_null = v.value == NULL;
    bitmasks = env_cb(51 | 0x10000, NULL);                          /* GET_INPUT_BITMASKS */
    env_cb(11, NULL);                                               /* SET_INPUT_DESCRIPTORS */
    env_cb(0xFFFF, NULL);                                           /* unknown: must say no */
}
EXPORT void retro_deinit(void) {}

EXPORT void retro_get_system_info(struct retro_system_info *i) {
    memset(i, 0, sizeof *i);
    i->library_name = "FakeCore";
    i->library_version = "1.0";
    i->valid_extensions = "nes";
    i->need_fullpath = getenv("FAKE_CORE_FULLPATH") != NULL;
}
EXPORT void retro_get_system_av_info(struct retro_system_av_info *a) {
    a->geometry.base_width = FW; a->geometry.base_height = FH;
    a->geometry.max_width = FW; a->geometry.max_height = FH;
    a->geometry.aspect_ratio = 4.0f / 3.0f;
    a->timing.fps = 60.0; a->timing.sample_rate = 48000.0;
}
EXPORT void retro_set_controller_port_device(unsigned port, unsigned device) { (void)port; (void)device; }
EXPORT void retro_reset(void) { px = 76; py = 56; }

EXPORT bool retro_load_game(const struct retro_game_info *g) {
    if (!g || !g->path) return false;
    snprintf(rompath, sizeof rompath, "%s", g->path);
    got_data = g->data != NULL;
    rom_size = g->size;
    return true;
}
EXPORT void retro_unload_game(void) {}

static uint32_t pack(int r, int g, int b) {
    if (fmt == 1) return (uint32_t)(r << 16 | g << 8 | b);
    if (fmt == 2) return (uint32_t)((r >> 3) << 11 | (g >> 2) << 5 | (b >> 3));
    return (uint32_t)((r >> 3) << 10 | (g >> 3) << 5 | (b >> 3));
}

EXPORT void retro_run(void) {
    poll_cb();
    polls++;
    unsigned m = 0;
    if (bitmasks) m = (unsigned)state_cb(0, 1, 0, 256);
    else for (unsigned id = 0; id < 16; id++) if (state_cb(0, 1, 0, id)) m |= 1u << id;
    last_mask = m;
    if (m & (1u << 4)) py--;   /* UP */
    if (m & (1u << 5)) py++;   /* DOWN */
    if (m & (1u << 6)) px--;   /* LEFT */
    if (m & (1u << 7)) px++;   /* RIGHT */
    if (px < 0) px = 0;
    if (py < 0) py = 0;
    if (px > FW - 8) px = FW - 8;
    if (py > FH - 8) py = FH - 8;
    if (m & (1u << 8)) { sram[0] = 0x42; sram[1]++; }   /* A */
    frames++;
    if (exit_at && frames == (unsigned)exit_at) exit(3);
    audio_batch_cb(audio, 800);
    if (frames % 4 == 0) { video_cb(NULL, FW, FH, 0); return; }
    uint32_t bg = pack((frames * 3) & 0xFF, 40, 200 - (frames & 0x7F));
    uint32_t fg = pack(255, 255, 255);
    int bpp = fmt == 1 ? 4 : 2;
    for (int y = 0; y < FH; y++)
        for (int x = 0; x < FW; x++) {
            uint32_t c = (x >= px && x < px + 8 && y >= py && y < py + 8) ? fg : bg;
            if (bpp == 4) pix[y * FW + x] = c;
            else ((uint16_t *)pix)[y * FW + x] = (uint16_t)c;
        }
    video_cb(pix, FW, FH, (size_t)FW * bpp);
}

EXPORT size_t retro_serialize_size(void) { return 16; }
EXPORT bool retro_serialize(void *data, size_t size) {
    if (size < 16) return false;
    int32_t s[4] = { px, py, (int32_t)frames, 7 };
    memcpy(data, s, 16);
    return true;
}
EXPORT bool retro_unserialize(const void *data, size_t size) {
    if (size < 16) return false;
    int32_t s[4];
    memcpy(s, data, 16);
    px = s[0]; py = s[1];
    return s[3] == 7;
}
EXPORT void *retro_get_memory_data(unsigned id) { return id == 0 ? sram : NULL; }
EXPORT size_t retro_get_memory_size(unsigned id) { return id == 0 ? sizeof sram : 0; }

EXPORT const char *fake_report(void) {
    snprintf(report, sizeof report,
             "{\"fmt\":%d,\"fmt_ok\":%d,\"dupe\":%d,\"var_ret\":%d,\"var_null\":%d,\"bitmasks\":%d,"
             "\"sysdir\":\"%s\",\"savedir\":\"%s\",\"got_data\":%d,\"rom_size\":%u,\"frames\":%u,"
             "\"x\":%d,\"y\":%d,\"mask\":%u,\"sram0\":%u}",
             fmt, fmt_ok, dupe_ok, var_ret, var_null, bitmasks, "", "", got_data, (unsigned)rom_size,
             frames, px, py, last_mask, sram[0]);
    return report;
}
EXPORT const char *fake_dirs(void) {
    snprintf(report, sizeof report, "%s\n%s\n%s", sysdir, savedir, rompath);
    return report;
}
EXPORT void fake_set_sram0(unsigned v) { sram[0] = (uint8_t)v; }
EXPORT unsigned fake_sram0(void) { return sram[0]; }
