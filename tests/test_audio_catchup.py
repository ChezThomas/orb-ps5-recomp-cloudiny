# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import subprocess

import pytest

from scripts.build_orbitals_ps5 import DEFAULT_UPSTREAM, stage_runtime_sources


def test_catchup_interpolates_between_adjacent_source_frames(tmp_path):
    cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
    if cc is None:
        pytest.skip("host C compiler required")

    staged = stage_runtime_sources(DEFAULT_UPSTREAM, tmp_path / "staged")
    source = tmp_path / "render.c"
    source.write_text(r"""
#include <stdio.h>
#include "audio_queue.h"

int main(void) {
    enum { block = 240, input_frames = 38 * block, output_frames = 20 * block };
    float input[input_frames * 2], out[block * 2];
    SwrAudioQueue q;
    if (!swr_aq_init(&q, 48000)) return 1;
    q.reserve = 1440;
    q.prime = 960;
    for (unsigned i = 0; i < input_frames; i++) {
        float tone = (float)(0.25 * cos(2.0 * 3.141592653589793 * i / 48.0));
        input[2*i] = tone;
        input[2*i+1] = -tone;
    }
    for (unsigned i = 0; i < input_frames; i += block)
        if (swr_aq_push(&q, input + 2*i, block) != block) return 1;

    double pos = 0.0, peak = 0.0, max_error = 0.0;
    for (unsigned start = 0; start < output_frames; start += block) {
        swr_aq_render(&q, out, block, 0);
        if (q.rate <= 1.0) return 1;
        for (unsigned i = 0; i < block; i++) {
            unsigned n = (unsigned)pos;
            for (unsigned ch = 0; ch < 2; ch++) {
                double a = input[2*n + ch], b = input[2*(n+1) + ch];
                double expected = a + (b - a) * (pos - n);
                if (!isfinite(out[2*i + ch])) return 1;
                peak = fmax(peak, fabs(out[2*i + ch]));
                max_error = fmax(max_error, fabs(out[2*i + ch] - expected));
            }
            pos += q.rate;
        }
    }
    printf("%.9f %.9f\n", peak, max_error);
    swr_aq_free(&q);
    return 0;
}
""", encoding="utf-8")
    exe = tmp_path / "render.exe"
    subprocess.run([cc, "-std=c11", "-I", str(staged), str(source), "-lm", "-o", str(exe)], check=True)
    result = subprocess.run([str(exe)], check=True, capture_output=True, text=True)
    peak, error = map(float, result.stdout.split())
    assert peak <= 0.250001
    assert error < 1e-6


def test_backlog_catchup_and_low_latency_slowdown_cushion(tmp_path):
    """Upstream v0.1.7.4 5% backlog drain + real 16.7ms low_water cushion even under reserve=1920."""
    cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
    if cc is None:
        pytest.skip("host C compiler required")

    staged = stage_runtime_sources(DEFAULT_UPSTREAM, tmp_path / "staged")
    source = tmp_path / "backlog_and_lowwater.c"
    source.write_text(r"""
#include <assert.h>
#include <stdio.h>
#include "audio_queue.h"

int main(void) {
    float block[240 * 2], out[240 * 2];
    for (unsigned i = 0; i < 480; ++i) block[i] = 0.25f;

    /* 1) Upstream v0.1.7.4: backlog > 3*reserve drains up to +5% without touching steady rate. */
    SwrAudioQueue q;
    assert(swr_aq_init(&q, 48000));
    q.reserve = 1920;
    q.prime = 720;
    for (int i = 0; i < 190; ++i) assert(swr_aq_push(&q, block, 240) == 240);
    double fastest = 0.0;
    for (int tick = 0; tick < 8000; ++tick) {
        assert(swr_aq_push(&q, block, 240) == 240);
        swr_aq_render(&q, out, 240, 0);
        if (q.rate > fastest) fastest = q.rate;
    }
    assert(q.count <= 3 * 1920 + 240 && fastest <= 1.0501 && fastest > 1.02 && q.underrun_frames == 0);
    for (int tick = 0; tick < 400; ++tick) {
        assert(swr_aq_push(&q, block, 240) == 240);
        swr_aq_render(&q, out, 240, 0);
    }
    assert(q.rate <= 1.0001 && q.rate >= 0.99);
    swr_aq_free(&q);

    /* 2) Under low_latency reserve=1920, falling to 480 frames (10ms) engages <0.95 slowdown cushion. */
    assert(swr_aq_init(&q, 48000));
    q.reserve = 1920;
    q.prime = 720;
    assert(swr_aq_push(&q, block, 240) == 240);
    assert(swr_aq_push(&q, block, 240) == 240);
    q.primed = 1;
    q.rate = 0.992;
    swr_aq_render(&q, out, 240, 0);
    assert(q.rate < 0.96);
    swr_aq_free(&q);
    return 0;
}
""", encoding="utf-8")
    exe = tmp_path / "backlog_and_lowwater"
    subprocess.run([cc, "-std=c11", "-I", str(staged), str(source), "-lm", "-o", str(exe)], check=True)
    subprocess.run([str(exe)], check=True, timeout=10)
