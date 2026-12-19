/*
 * orbitals-ps5-recomp — PS5 main() entry point & static module bridge.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "orbitals_plat_ps5.h"
#include "module_abi.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

extern int32_t sceSystemServiceHideSplashScreen(void);
extern int swr_main(int argc, char **argv);
extern const SwrModule *swr_module(void);

/* Resolve loose-folder data root from /app0/orbitals_data_root.txt (used when data resides on /mnt/ext1/orbitals-ps5 etc.).
 * Writable saves/, radv-shader-cache/, logs/, and Orbitals.ini always remain in ORBITALS_PS5_DATA_ROOT (/data/orbitals-ps5). */
static void resolve_loose_data_root(char *out, size_t cap) {
    snprintf(out, cap, "%s", ORBITALS_PS5_DATA_ROOT);
    FILE *rf = fopen("/app0/orbitals_data_root.txt", "r");
    if (rf) {
        char line[256] = {0};
        if (fgets(line, sizeof line, rf)) {
            size_t len = strlen(line);
            while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r' || line[len - 1] == ' ' || line[len - 1] == '\t')) {
                line[--len] = '\0';
            }
            while (len > 0 && line[len - 1] == '/') {
                line[--len] = '\0';
            }
            if ((strncmp(line, "/data/", 6) == 0 || strncmp(line, "/mnt/", 5) == 0) && strstr(line, "/..") == NULL) {
                snprintf(out, cap, "%s", line);
            }
        }
        fclose(rf);
    } else if (access("/mnt/ext1/orbitals-ps5/Orbitals_data/exefs/main.npdm", R_OK) == 0) {
        snprintf(out, cap, "%s", "/mnt/ext1/orbitals-ps5");
    }
}

/* Seed writable /data/orbitals-ps5/Orbitals.ini once from /app0/Orbitals.ini or loose data root. */
static void seed_ini_from_app0(const char *loose_root) {
    const char *dst_path = ORBITALS_PS5_DATA_ROOT "/Orbitals.ini";
    if (access(dst_path, R_OK) == 0) return;
    char loose_ini[320];
    snprintf(loose_ini, sizeof loose_ini, "%s/Orbitals.ini", loose_root);
    const char *src_path = (access("/app0/Orbitals.ini", R_OK) == 0) ? "/app0/Orbitals.ini" : loose_ini;
    if (access(src_path, R_OK) != 0) return;
    FILE *src = fopen(src_path, "rb");
    if (!src) return;
    FILE *dst = fopen(dst_path, "wb");
    if (dst) {
        char buf[4096];
        size_t n;
        while ((n = fread(buf, 1, sizeof buf, src)) > 0) (void)fwrite(buf, 1, n, dst);
        fclose(dst);
    }
    fclose(src);
}

/* Satisfy runtime/main.c weak hook so dlopen() is bypassed completely on PS5. */
const SwrModule *swr_module_static(void) {
    return swr_module();
}

int main(int argc, char **argv) {
    (void)argc;
    (void)argv;

    (void)sceSystemServiceHideSplashScreen();
    (void)mkdir(ORBITALS_PS5_DATA_ROOT, 0777);
    (void)mkdir(ORBITALS_PS5_LOGS_DIR, 0777);
    (void)mkdir(ORBITALS_PS5_SAVES_ROOT, 0777);
    (void)mkdir(ORBITALS_PS5_DATA_ROOT "/radv-shader-cache", 0777);
    (void)mkdir(ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn", 0777);
    (void)mkdir(ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn/vk", 0777);

    /* PS5 libSceLibcInternal flushes stderr synchronously (700-1800 ms VFS stalls):
     * silence stdout/stderr by default unless verbose.flag or ORBITALS_PS5_VERBOSE=1 is set. */
    {
        const char *vb = getenv("ORBITALS_PS5_VERBOSE");
        if ((!vb || !atoi(vb)) && access(ORBITALS_PS5_DATA_ROOT "/verbose.flag", R_OK) != 0) {
            (void)freopen("/dev/null", "w", stdout);
            (void)freopen("/dev/null", "w", stderr);
        }
    }

    char user_save[256] = {0};
    if (orbitals_ps5_user_save_dir(user_save, sizeof user_save)) {
        setenv("ORBITALS_PS5_SAVE_DIR", user_save, 1);
    }

    /* Persistent Mesa/RADV disk shader cache defaults (do NOT force RADV_DEBUG=nongg: stalls UE5 GS on PS5 NAVI21) */
    setenv("HOME", ORBITALS_PS5_DATA_ROOT, 0);
    setenv("XDG_DATA_HOME", ORBITALS_PS5_DATA_ROOT, 0);
    setenv("MESA_SHADER_CACHE_DIR", ORBITALS_PS5_DATA_ROOT "/radv-shader-cache", 0);
    setenv("MESA_SHADER_CACHE_MAX_SIZE", "2G", 0);

    /* PS5 runtime & Vulkan NVN defaults (never override explicit env) */
    setenv("SWR_GPU", "nvn", 0);
    setenv("NXRT_GFX", "vulkan", 0);
    setenv("SWR_NO_NXS_LIVE", "1", 0);
    setenv("NXRT_SHADER_TOOL", "off", 0);
    setenv("NXRT_VK_VALIDATION", "0", 0);       /* Issue #45: disable Vulkan validation layer lookup/overhead */
    setenv("NXRT_VK_FLIGHT", "0", 0);           /* disable flight recorder overhead */
    setenv("NXRT_VK_STAGING_MB", "256", 0);     /* eliminate staging overflow waits in 2P UE5 scenes */
    setenv("NXRT_VK_WB_GPU", "1", 0);           /* GPU compute writeback diff (frees Zen 2 CPU) */
    setenv("NXRT_VK_WB_BASE_DEVICE", "1", 0);   /* keep 50MB/frame writeback snapshots in device mem */
    setenv("NXRT_VK_UMA_ZERO_COPY", "1", 0);    /* Golden Rule 2.2: PS5 RADV NAVI21 zero-copy UMA host-pointer pools */
    setenv("NXRT_VK_DEFER", "0", 0);            /* free 1 Zen 2 core for UE5 + avoid 64MB deferred ring copy */
    setenv("NXRT_VK_COMPLETION_WAKE", "1", 0);  /* wake completion thread immediately (avoid Sleep(1) poll) */
    setenv("NXRT_VK_PUSH_DESC", "0", 0);        /* pooled sets enable set_reuse for FS+CS (faster on RADV NAVI21 than push desc) */
    setenv("NXRT_VK_SEEN_BITS", "15", 0);       /* 32K-entry vkm_use range table (eliminates 4.8k/frame hash collisions) */
    setenv("NXRT_VK_CB_RELEASE", "0", 0);       /* reuse RADV command pool BOs instead of freeing 450x/s */
    setenv("NXRT_VK_SPLIT_MS", "16", 0);        /* reduce mid-frame splits on fast 2.4ms PS5 GPU */
    setenv("NXRT_VK_BATCH", "2", 0);            /* flush GPU batches every 2 submissions so GPU overlaps translation (cuts SyncWait) */
    setenv("SWR_SYNC_TARGET_FENCE", "1", 0);    /* wake SyncWait on target fence instead of draining queue */
    setenv("SWR_PACE", "0", 0);                 /* avoid CPU spin-sleep in swr_present_pace (prevents Wwise underruns) */
    setenv("NXRT_VK_SLOW_MS", "250", 0);        /* avoid synchronous UFS fflush spam on every 50 ms frame */
    setenv("NXRT_VK_RT_UNBIND_KEEP", "1", 0);   /* avoid redundant RADV render pass ends */
    setenv("NXRT_VK_PHASES", "0", 0);           /* opt-in profiling (disabled by default to save CPU) */
    setenv("NXRT_VK_SHOT_WINDOW", "1", 0);      /* also emit snap.window.png (real swapchain w/ HUD + FrameGen) on snap.flag */
    /* All-in-one .ffpkg (ShadowMountPlus mounts the UFS2 image read-only at /app0):
     * read game assets & pre-translated shader pack directly from /app0 when bundled,
     * allowing a writable /data shader pack or pipeline seed to override /app0 for fast hot-swaps,
     * while keeping saves/, radv-shader-cache/, Orbitals.ini, and logs/ writable in /data/orbitals-ps5. */
    char loose_root[256] = {0};
    resolve_loose_data_root(loose_root, sizeof loose_root);
    seed_ini_from_app0(loose_root);

    char loose_game[320], loose_cache_dir[320], loose_pack[360], loose_seed[360];
    snprintf(loose_game, sizeof loose_game, "%s/Orbitals_data", loose_root);
    snprintf(loose_cache_dir, sizeof loose_cache_dir, "%s/Orbitals_nvn/cache", loose_root);
    snprintf(loose_pack, sizeof loose_pack, "%s/Orbitals_nvn/cache/orbitals_shaders.pack", loose_root);
    snprintf(loose_seed, sizeof loose_seed, "%s/Orbitals_nvn/pipeline_seed.tsv", loose_root);

    if (access("/app0/Orbitals_data/exefs/main.npdm", R_OK) == 0) {
        setenv("ORBITALS_PS5_GAME_DATA_DIR", "/app0/Orbitals_data", 0);
    } else {
        char loose_npdm[360];
        snprintf(loose_npdm, sizeof loose_npdm, "%s/exefs/main.npdm", loose_game);
        if (access(loose_npdm, R_OK) == 0) {
            setenv("ORBITALS_PS5_GAME_DATA_DIR", loose_game, 0);
        }
    }
    if (access(loose_pack, R_OK) == 0) {
        setenv("NXRT_SHADER_CACHE", loose_cache_dir, 0);
    } else if (access(ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn/cache/orbitals_shaders.pack", R_OK) == 0) {
        setenv("NXRT_SHADER_CACHE", ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn/cache", 0);
    } else if (access("/app0/Orbitals_nvn/cache/orbitals_shaders.pack", R_OK) == 0) {
        setenv("NXRT_SHADER_CACHE", "/app0/Orbitals_nvn/cache", 0);
    } else {
        setenv("NXRT_SHADER_CACHE", ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn/cache", 0);
    }
    if (access(loose_seed, R_OK) == 0) {
        setenv("NXRT_VK_PIPELINE_SEED", loose_seed, 0);
    } else if (access(ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn/pipeline_seed.tsv", R_OK) == 0) {
        setenv("NXRT_VK_PIPELINE_SEED", ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn/pipeline_seed.tsv", 0);
    } else if (access("/app0/Orbitals_nvn/pipeline_seed.tsv", R_OK) == 0) {
        setenv("NXRT_VK_PIPELINE_SEED", "/app0/Orbitals_nvn/pipeline_seed.tsv", 0);
    }
    setenv("NXRT_VK_CACHE_DIR", ORBITALS_PS5_DATA_ROOT "/Orbitals_nvn/vk", 0);
    {
        const char *res_env = "1920x1080";
        FILE *ifp = fopen(ORBITALS_PS5_DATA_ROOT "/Orbitals.ini", "r");
        if (ifp) {
            char ln[256];
            while (fgets(ln, sizeof ln, ifp)) {
                int dr = 0;
                if (sscanf(ln, " display_resolution = %d", &dr) == 1) {
                    if (dr == 1440) res_env = "2560x1440";
                    else if (dr == 2160) res_env = "3840x2160";
                }
            }
            fclose(ifp);
        }
        setenv("ORBITALS_PS5_RES", res_env, 0);
    }

    orbitals_ps5_klog("[orbitals-ps5] === Orbitals PS5-Port (PPSA99201) boot ===\n");
    {
        OrbitalsPs5Arena ar;
        if (orbitals_mem_query_arena(&ar)) {
            char buf[256];
            snprintf(
                buf, sizeof buf,
                "[orbitals-ps5] boot memory: dmem_free=%llu/%lluMiB fmem_free=%lluMiB floor_ok=%d save=%s\n",
                (unsigned long long)(ar.dmem_free_bytes >> 20),
                (unsigned long long)(ar.dmem_total_bytes >> 20),
                (unsigned long long)(ar.fmem_free_bytes >> 20),
                ar.floor_ok,
                user_save
            );
            orbitals_ps5_klog(buf);
        }
    }

    orbitals_vm_install_fault_handlers();
    orbitals_ps5_watchdog_start();

    char *ps5_argv[2] = { (char *)(ORBITALS_PS5_DATA_ROOT "/Orbitals"), NULL };
    return swr_main(1, ps5_argv);
}
