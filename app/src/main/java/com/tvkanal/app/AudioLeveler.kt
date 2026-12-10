package com.tvkanal.app

import android.media.audiofx.DynamicsProcessing
import android.os.Build
import android.util.Log

/**
 * Ses dengeleme: kanallar, reklamlar ve yayın kalitesi değiştikçe ses seviyesi inip
 * çıkmasın. Android 9+ (API 28) DynamicsProcessing ile yumuşak bir sıkıştırıcı
 * (eşik -20 dB, 3:1) ve ardından hafif kazanç uygular. Desteklemeyen TV'de sessizce kapalı kalır.
 */
class AudioLeveler {
    private var dp: Any? = null
    private var session = 0

    fun attach(sessionId: Int) {
        if (Build.VERSION.SDK_INT < 28 || sessionId <= 0 || sessionId == session) return
        release()
        session = sessionId
        dp = try {
            val channels = 2
            val cfg = DynamicsProcessing.Config.Builder(
                DynamicsProcessing.VARIANT_FAVOR_FREQUENCY_RESOLUTION, channels,
                false, 0, false, 0, false, 0, true,
            ).build()
            DynamicsProcessing(0, sessionId, cfg).apply {
                for (ch in 0 until channels) {
                    setLimiterByChannelIndex(
                        ch,
                        DynamicsProcessing.Limiter(
                            /* inUse = */ true, /* enabled = */ true, /* linkGroup = */ 0,
                            /* attackTime ms = */ 10f, /* releaseTime ms = */ 400f,
                            /* ratio = */ 3f, /* threshold dB = */ -20f, /* postGain dB = */ 7f,
                        ),
                    )
                }
                enabled = true
            }
        } catch (e: Throwable) {
            Log.w("AudioLeveler", "Ses dengeleme açılamadı", e)
            null
        }
    }

    fun release() {
        if (Build.VERSION.SDK_INT >= 28) {
            try { (dp as? DynamicsProcessing)?.release() } catch (_: Throwable) {}
        }
        dp = null
        session = 0
    }
}
