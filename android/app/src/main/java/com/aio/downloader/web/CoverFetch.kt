package com.aio.downloader.web

import android.net.Uri
import android.util.Log
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import java.io.ByteArrayInputStream
import java.io.FilterInputStream
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL

/**
 * Remote covers whose host refuses the UI WebView's own request (it would send the
 * asset origin as Referer and get an error image): most want their site's Referer
 * (hotlink protection), MangaDex a User-Agent that is no browser's. Some answers also
 * forbid other origins to show them (Cross-Origin-Resource-Policy, not copied into the
 * response here). The table is the contract's COVER_HEADERS, the same one main.js's
 * webRequest hooks use on desktop. [UiPage]'s shouldInterceptRequest hands those
 * requests here (plan §16.6); everything else goes to the network as the WebView sends it.
 *
 * Runs on a WebView IO thread (shouldInterceptRequest's), where a blocking
 * fetch is expected. Only GETs; a failure answers 502 instead of null, since
 * null would let the WebView retry without the headers and get the same
 * refusal. A redirect HttpURLConnection does not follow (http ↔ https) also
 * answers 502: WebResourceResponse refuses a 3xx status by throwing, and a
 * throw here would take the app down.
 */
object CoverFetch {
    private const val TAG = "AioWeb"
    private const val TIMEOUT_MS = 20_000

    /** The headers to send for [url], or null when its host needs none. */
    fun headersFor(url: Uri): Map<String, String>? {
        val host = url.host?.lowercase() ?: return null
        if (url.scheme != "http" && url.scheme != "https") return null
        return Contract.COVER_HEADERS.entries.firstOrNull { (suffix, _) -> host.endsWith(".$suffix") }?.value
    }

    fun fetch(request: WebResourceRequest, headers: Map<String, String>, userAgent: String?): WebResourceResponse? {
        if (request.method != "GET") return null
        return try {
            val conn = (URL(request.url.toString()).openConnection() as HttpURLConnection).apply {
                connectTimeout = TIMEOUT_MS
                readTimeout = TIMEOUT_MS
                instanceFollowRedirects = true
                setRequestProperty("Accept", request.requestHeaders["Accept"] ?: "image/*,*/*;q=0.8")
                if (!userAgent.isNullOrEmpty()) setRequestProperty("User-Agent", userAgent)
                headers.forEach { (name, value) -> setRequestProperty(name, value) } // after the WebView's own User-Agent
            }
            val code = conn.responseCode
            if (code in 300..399) {
                conn.disconnect()
                return badGateway()
            }
            val body: InputStream = (if (code >= 400) conn.errorStream else conn.inputStream)
                ?: ByteArrayInputStream(ByteArray(0))
            val type = conn.contentType?.substringBefore(';')?.trim().orEmpty().ifEmpty { "application/octet-stream" }
            val reason = conn.responseMessage?.takeIf { it.isNotBlank() } ?: if (code < 400) "OK" else "Error"
            // Closing the body must also release the connection.
            val stream = object : FilterInputStream(body) {
                override fun close() {
                    try {
                        super.close()
                    } finally {
                        conn.disconnect()
                    }
                }
            }
            WebResourceResponse(type, null, code, reason, mapOf("Cache-Control" to "max-age=86400"), stream)
        } catch (e: Exception) { // IOException, and anything the response constructor refuses
            Log.w(TAG, "cover ${request.url.host}: ${e.message}")
            badGateway()
        }
    }

    private fun badGateway() =
        WebResourceResponse("text/plain", "utf-8", 502, "Bad Gateway", emptyMap(), ByteArrayInputStream(ByteArray(0)))
}
