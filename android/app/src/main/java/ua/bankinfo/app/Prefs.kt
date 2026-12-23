package ua.bankinfo.app

import android.content.Context
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import java.net.URLDecoder

/** Адрес бота, токен устройства и последний выбор на экранах. Хранятся только в приложении (без бэкапа). */
class Prefs(context: Context) {
    private val sp = context.getSharedPreferences("link", Context.MODE_PRIVATE)

    val url: String get() = sp.getString("url", "") ?: ""
    val token: String get() = sp.getString("token", "") ?: ""
    val linked: Boolean get() = url.isNotBlank() && token.isNotBlank()

    /** Имя телефона в боте (/app list), для подсказки «/app revoke <имя>». */
    var device: String
        get() = sp.getString("device", "") ?: ""
        set(v) = sp.edit().putString("device", v).apply()

    /** Почему открыт экран подключения: Session.LOST_* или пусто. */
    var lost: String
        get() = sp.getString("lost", "") ?: ""
        set(v) = sp.edit().putString("lost", v).apply()

    /** Последний выбор на экране (банк, валюта, период): приложение открывается с ним. */
    fun choice(name: String, default: String): String = sp.getString("ui_$name", null) ?: default
    fun choose(name: String, value: String) = sp.edit().putString("ui_$name", value).apply()

    /** Push на этот телефон: выключенные виды остаются в истории, но не показываются. */
    var pushOn: Boolean
        get() = sp.getBoolean("push_on", true)
        set(v) = sp.edit().putBoolean("push_on", v).apply()
    var kindsOff: Set<String>
        get() = sp.getStringSet("push_kinds_off", null)?.toSet() ?: emptySet()
        set(v) = sp.edit().putStringSet("push_kinds_off", v).apply()

    /** Разрешение на уведомления уже спрашивали сами: дальше только по кнопке в «Ещё». */
    var pushAsked: Boolean
        get() = sp.getBoolean("push_asked", false)
        set(v) = sp.edit().putBoolean("push_asked", v).apply()

    /** Вход по отпечатку: выключен, пока не включат в «Ещё». */
    var lock: Boolean
        get() = sp.getBoolean("lock", false)
        set(v) = sp.edit().putBoolean("lock", v).apply()

    fun link(url: String, token: String) =
        sp.edit().putString("url", url).putString("token", token).remove("device").remove("lost").apply()

    /** Отключить телефон: токен забываем, выбор на экранах остаётся. */
    fun unlink(why: String) = sp.edit().remove("token").putString("lost", why).apply()
}

/** Ссылка из QR-кода бота: bankinfo://link?t=<одноразовый код>&f=<адрес API> (bot/app_link.py). */
data class LinkInfo(val token: String, val url: String)

fun parseLink(raw: String): LinkInfo? {
    // из буфера может прийти и весь текст сообщения бота, берём из него саму ссылку
    val query = Regex("""bankinfo://link/?\?(\S+)""").find(raw)?.groupValues?.get(1) ?: return null
    val q = query.split("&").associate { p ->
        p.substringBefore("=") to
            runCatching { URLDecoder.decode(p.substringAfter("=", ""), "UTF-8") }.getOrDefault("")
    }
    val token = q["t"].orEmpty()
    val url = q["f"].orEmpty().trim().trimEnd('/')
    return if (token.isBlank() || url.isBlank()) null else LinkInfo(token, url)
}

/** Токен уходит только по HTTPS; ошибка в адресе (порт больше 65535, пробел) не должна закрыть приложение. */
fun goodUrl(url: String): Boolean = url.toHttpUrlOrNull()?.isHttps == true
