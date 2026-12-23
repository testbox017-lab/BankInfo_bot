package ua.bankinfo.app

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

/**
 * Подключение телефона к боту, одно на все экраны. Если бот ответил, что токен больше не действует,
 * сразу показываем экран подключения с причиной и больше запросов не шлём.
 */
object Session {
    const val LOST_TOKEN = "token"             // токен отозван (/app revoke или новый QR с тем же именем)
    const val LOST_OFFLINE = "logout_offline"  // вышли без связи: на боте телефон ещё числится

    /** Растёт при каждом подключении, отключении и смене причины: экран перечитывает Prefs. */
    val changes = MutableStateFlow(0)
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private fun changed() = changes.update { it + 1 }

    /** [context] нужен экранный: из него берётся язык, выбранный в приложении. */
    fun api(context: Context): Api {
        val app = context.applicationContext
        val prefs = Prefs(app)
        val token = prefs.token
        return Api(prefs.url, token, context.getString(R.string.api_lang), Offline(Offline.dir(app.filesDir), token)) {
            rejected(app, token)
        }
    }

    @Synchronized
    fun link(context: Context, url: String, token: String) {
        Offline.wipe(context.filesDir)
        History.of(context.filesDir).clear()        // могли подключить к другому пользователю
        Prefs(context).link(url, token)
        Lock.open.value = true      // телефон только что подключили сами, отпечаток сразу не спрашиваем
        changed()
        Widget.poke(context, now = true)
    }

    /** Бот не принял токен. Ответ на старый токен после нового подключения не считается. */
    @Synchronized
    private fun rejected(context: Context, token: String) {
        val prefs = Prefs(context)
        if (prefs.token != token || token.isBlank()) return
        prefs.unlink(LOST_TOKEN)
        Offline.wipe(context.filesDir)
        Push.disconnected(context)
        changed()
    }

    /** «Выйти из аккаунта»: сначала стираем подключение на телефоне, потом бот отзывает токен. */
    @Synchronized
    fun logout(context: Context) {
        val app = context.applicationContext
        val prefs = Prefs(app)
        val old = Api(prefs.url, prefs.token)
        prefs.unlink("")
        Offline.wipe(app.filesDir)
        History.of(app.filesDir).clear()
        Push.disconnected(app)      // после unlink: иначе служба успела бы отправить боту новый адрес
        changed()
        scope.launch {
            val told = try {
                old.logout()
                true
            } catch (_: ApiError.BadToken) {
                true
            } catch (_: Exception) {
                false
            }
            if (!told) forgotten(prefs)
        }
    }

    @Synchronized
    private fun forgotten(prefs: Prefs) {
        if (prefs.linked) return        // за это время телефон уже подключили снова
        prefs.lost = LOST_OFFLINE
        changed()
    }
}
