package ua.bankinfo.app

import kotlinx.coroutines.suspendCancellableCoroutine
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import java.math.BigDecimal
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** Ошибки API: нет связи, токен отозван, банк не ответил боту, прочее. */
sealed class ApiError(msg: String) : Exception(msg) {
    class Network(msg: String) : ApiError(msg)
    class BadToken : ApiError("unauthorized")
    class BadUrl : ApiError("bad_url")
    class Source : ApiError("source_unavailable")          // банк или НБУ не ответил боту
    class Rejected(val error: String) : ApiError(error)    // бот не принял значение (400)
    class Busy : ApiError("too_many")                      // 429: ограничение частоты
    class Server(val code: Int) : ApiError("HTTP $code")
}

/** Ответ целиком: тело читаем ещё в потоке OkHttp, отмена корутины обрывает и чтение. */
class Reply(val code: Int, val body: ByteArray)

/** Запрос без блокировки потока: отмена корутины (ушли с экрана, тайм-аут) сразу обрывает его. */
suspend fun Call.await(): Reply = suspendCancellableCoroutine { cont ->
    cont.invokeOnCancellation { cancel() }
    enqueue(object : Callback {
        override fun onFailure(call: Call, e: IOException) {
            if (cont.isActive) cont.resumeWithException(e)
        }

        override fun onResponse(call: Call, response: Response) {
            val r = runCatching { response.use { Reply(it.code, it.body.bytes()) } }
            if (!cont.isActive) return
            r.fold({ cont.resume(it) }, { cont.resumeWithException(it) })
        }
    })
}

/**
 * Клиент HTTP API бота (bot/api.py). Менять можно только свои настройки уведомлений.
 * onRejected: бот сам ответил, что токен больше не действует (/app revoke), см. Session.
 */
class Api(
    private val base: String,
    private val token: String,
    private val lang: String = "uk",
    private val offline: Offline? = null,       // куда складывать последние ответы для показа без связи
    private val fromPhone: Boolean = false,     // отвечать только из них, без сети
    private val onRejected: () -> Unit = {},
) {
    /** Для saved(): время самого старого из прочитанных ответов. */
    var savedAt = Long.MAX_VALUE
        private set

    /** Тот же бот, но ответы последние сохранённые на телефоне (нет такого: NotSaved). */
    fun saved() = Api(base, token, lang, offline, fromPhone = true)

    private suspend fun bytes(path: String, body: JSONObject?, timeout: Long): ByteArray {
        if (fromPhone) {
            val r = if (body == null && offline != null) offline.get(path) else throw NotSaved()
            savedAt = minOf(savedAt, r.at)
            return r.body
        }
        val url = (base + path).toHttpUrlOrNull() ?: throw ApiError.BadUrl()
        val req = Request.Builder().url(url).header("Authorization", "Bearer $token")
        // POST сам не повторяется: OkHttp иначе шлёт его ещё раз по другому адресу сервера
        val http = if (body == null) client else postClient
        if (body != null) req.post(body.toString().toRequestBody("application/json".toMediaType()))
        val call = http.newCall(req.build())
        call.timeout().timeout(timeout, TimeUnit.SECONDS)
        val r = try {
            call.await()
        } catch (e: IOException) {
            throw ApiError.Network(e.message ?: e.javaClass.simpleName)
        }
        if (r.code in 200..299) return r.body
        val error = runCatching { JSONObject(String(r.body)).optString("error") }.getOrDefault("")
        throw when {
            // только ответ самого бота: чужая страница (Wi-Fi с входом, прокси) телефон не отключает
            r.code == 401 && error in TOKEN_ERRORS -> {
                onRejected()
                ApiError.BadToken()
            }
            r.code == 503 && error == "source_unavailable" -> ApiError.Source()
            r.code == 400 -> ApiError.Rejected(error)
            r.code == 429 -> ApiError.Busy()
            else -> ApiError.Server(r.code)
        }
    }

    private suspend fun json(path: String, body: JSONObject? = null, timeout: Long = 20): JSONObject {
        val data = bytes(path, body, timeout)
        val o = try {
            JSONObject(String(data))
        } catch (_: JSONException) {
            throw ApiError.Network("JSON")      // ответил не бот
        }
        if (body == null && !fromPhone) offline?.put(path, data)
        return o
    }

    /** Обмен кода из QR на постоянный токен (код после этого не действует). Ответ мог потеряться
     *  по дороге, поэтому повторяем один раз: бот на повтор отдаёт тот же токен. */
    suspend fun link(): String {
        val r = try {
            json("/api/v1/link", JSONObject())
        } catch (_: ApiError.Network) {
            json("/api/v1/link", JSONObject())
        }
        return r.optString("token").ifBlank { throw ApiError.Network("JSON") }
    }

    /** Выход из аккаунта: бот отзывает токен этого телефона. */
    suspend fun logout() { json("/api/v1/logout", JSONObject()) }

    suspend fun me(): Me = parseMe(json("/api/v1/me"))
    suspend fun sources(): Catalog = parseCatalog(json("/api/v1/sources?lang=$lang"))

    // бот может сам ждать ответа банка, поэтому предел больше обычного
    suspend fun rates(source: String): Rates = parseRates(json("/api/v1/rates?source=$source&lang=$lang", timeout = 40))
    suspend fun compare(ccy: String, kind: String): Compare =
        parseCompare(json("/api/v1/compare?ccy=$ccy&kind=$kind&lang=$lang", timeout = 40))
    suspend fun metals(): Metals = parseMetals(json("/api/v1/metals?lang=$lang", timeout = 40))
    suspend fun crypto(): Crypto = parseCrypto(json("/api/v1/crypto?lang=$lang", timeout = 40))
    suspend fun chart(source: String, ccy: String, days: Int): Chart =
        parseChart(json("/api/v1/chart?source=$source&ccy=$ccy&days=$days&lang=$lang", timeout = 60))

    private val settingsPath = "/api/v1/settings?lang=$lang"
    suspend fun settings(): Settings = parseSettings(json(settingsPath))

    /** Изменение настроек: бот отвечает настройками целиком, они же остаются на телефоне для показа без связи. */
    private suspend fun change(path: String, body: JSONObject): Settings {
        val o = json("$path?lang=$lang", body, timeout = 40)
        offline?.put(settingsPath, o.toString().toByteArray())
        return parseSettings(o)
    }

    suspend fun saveSettings(changes: JSONObject): Settings = change("/api/v1/settings", changes)
    suspend fun addAlert(t: AlertTarget, threshold: String): Settings = change(
        "/api/v1/alerts",
        JSONObject().put("kind", t.kind).put("ccy", t.ccy).put("side", t.side).put("threshold", threshold),
    )
    suspend fun deleteAlert(id: Int): Settings = change("/api/v1/alerts/delete", JSONObject().put("id", id))
    suspend fun alertValue(t: AlertTarget): BigDecimal =
        BigDecimal(json("/api/v1/alerts/value?kind=${t.kind}&ccy=${t.ccy}&side=${t.side}", timeout = 40).getString("value"))

    /** Адрес телефона в Firebase; null: push на него не слать. false: на сервере push не настроен. */
    suspend fun setFcm(token: String?): Boolean =
        json("/api/v1/fcm", JSONObject().put("token", token ?: JSONObject.NULL)).optBoolean("push")

    /** Пробный push с меткой id только на этот телефон. Код ответа, 0: нет связи. */
    suspend fun pushTest(id: String, delaySec: Int): Int = try {
        json("/api/v1/push/test?lang=$lang", JSONObject().put("id", id).put("delay", delaySec), timeout = 40)
        200
    } catch (e: ApiError) {
        when (e) {
            is ApiError.Network -> 0
            is ApiError.Busy -> 429
            is ApiError.Server -> e.code
            else -> 400
        }
    }

    companion object {
        private val TOKEN_ERRORS = setOf("unauthorized", "link_required")

        private val client: OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(60, TimeUnit.SECONDS)      // общий предел у каждого запроса свой (timeout)
            .build()
        private val postClient = client.newBuilder().retryOnConnectionFailure(false).build()
    }
}
