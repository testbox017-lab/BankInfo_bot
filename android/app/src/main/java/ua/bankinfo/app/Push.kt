package ua.bankinfo.app

import android.Manifest
import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import androidx.core.app.NotificationCompat
import com.google.firebase.FirebaseApp
import com.google.firebase.FirebaseOptions
import com.google.firebase.messaging.FirebaseMessaging
import com.google.firebase.messaging.FirebaseMessagingService
import com.google.firebase.messaging.RemoteMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** Firebase и каналы уведомлений готовим до любого экрана и до прихода push. */
class App : Application() {
    override fun onCreate() {
        super.onCreate()
        Push.channels(this)
        Push.init(this)
    }
}

/**
 * Push от бота (Firebase, только data; bot/push.py). У каждого вида сообщений свой канал: звук и важность
 * настраиваются в Android, и своя группа в шторке (NoteGroup). Каждое сообщение попадает в историю, даже если его вид выключен в «Ещё».
 * В фоне приложение ничего не опрашивает, только принимает push.
 */
object Push {
    const val RATE = "rate"
    const val DIGEST = "digest"
    const val NEWS = "news"

    /** Вид сообщений, он же id канала Android. */
    class Kind(val id: String, val icon: String, val title: Int, val importance: Int)

    val kinds = listOf(
        Kind(RATE, "📈", R.string.kind_rate, NotificationManager.IMPORTANCE_HIGH),
        Kind(DIGEST, "☀️", R.string.kind_digest, NotificationManager.IMPORTANCE_DEFAULT),
        Kind(NEWS, "📣", R.string.kind_news, NotificationManager.IMPORTANCE_DEFAULT),
    )

    /** Вид, которого эта версия ещё не знает, показываем как объявление. */
    private fun known(kind: String?) = kinds.firstOrNull { it.id == kind }?.id ?: NEWS

    private const val SEEN_MAX = 200

    /** Растёт с каждым push: открытая история перечитывает себя. */
    val arrived = MutableStateFlow(0)
    val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /** В сборке есть настройки Firebase (секрет GOOGLE_SERVICES_JSON в CI). */
    val built: Boolean get() = BuildConfig.FCM_APP_ID.isNotBlank()

    /** Названия каналов на языке [context]: вызывается и при открытии экрана, язык могли сменить. */
    fun channels(context: Context) {
        val nm = context.getSystemService(NotificationManager::class.java)
        kinds.forEach { nm.createNotificationChannel(NotificationChannel(it.id, context.getString(it.title), it.importance)) }
    }

    fun init(context: Context) {
        if (!built || FirebaseApp.getApps(context).isNotEmpty()) return
        FirebaseApp.initializeApp(
            context,
            FirebaseOptions.Builder()
                .setApplicationId(BuildConfig.FCM_APP_ID)
                .setApiKey(BuildConfig.FCM_API_KEY)
                .setProjectId(BuildConfig.FCM_PROJECT_ID)
                .setGcmSenderId(BuildConfig.FCM_SENDER_ID)
                .build(),
        )
    }

    // ----- адрес телефона в Firebase -----

    private val tokenLock = Mutex()

    private suspend fun token(): String = suspendCancellableCoroutine { cont ->
        FirebaseMessaging.getInstance().token.addOnCompleteListener { t ->
            if (t.isSuccessful && t.result != null) cont.resume(t.result)
            else cont.resumeWithException(t.exception ?: IllegalStateException("no FCM token"))
        }
    }

    /** Сообщить боту адрес телефона или, если push выключены в «Ещё», что слать не нужно.
     *  false: на сервере push не настроен. */
    suspend fun sync(context: Context): Boolean = tokenLock.withLock {
        val prefs = Prefs(context)
        if (!built || !prefs.linked) true else Session.api(context).setFcm(if (prefs.pushOn) token() else null)
    }

    /** Нет связи: повторим; не вышло и так, адрес уйдёт боту при следующем открытии приложения. */
    fun syncLater(context: Context) {
        val app = context.applicationContext
        scope.launch {
            for (wait in listOf(0L, 5_000L, 20_000L)) {
                delay(wait)
                if (runCatching { sync(app) }.isSuccess) break
            }
        }
    }

    /**
     * Телефон отключили от бота. Адрес Firebase удаляем: даже если бот о выходе не узнал, следующий push
     * Google отклонит, и бот забудет адрес. Если телефон уже подключили снова, адрес нужен, не трогаем.
     */
    fun disconnected(context: Context) {
        val app = context.applicationContext
        app.getSystemService(NotificationManager::class.java).cancelAll()
        seen(app).edit().clear().apply()
        Widget.disconnected(app)
        if (!built) return
        scope.launch {
            tokenLock.withLock {
                if (!Prefs(app).linked) runCatching {
                    suspendCancellableCoroutine { cont ->
                        FirebaseMessaging.getInstance().deleteToken().addOnCompleteListener { cont.resume(Unit) }
                    }
                }
            }
        }
    }

    // ----- показ -----

    private fun seen(context: Context) = context.getSharedPreferences("push_seen", Context.MODE_PRIVATE)

    /** Опоздавшее сообщение не заменяет в шторке более новое о том же сигнале. Номера у бота только растут. */
    @Synchronized
    private fun inOrder(context: Context, key: String, id: Long): Boolean {
        val sp = seen(context)
        if (id < sp.getLong(key, 0)) return false
        val e = sp.edit().putLong(key, id)
        if (sp.all.size > SEEN_MAX) sp.all.entries.sortedBy { it.value as? Long ?: 0 }.take(SEEN_MAX / 2)
            .forEach { if (it.key != key) e.remove(it.key) }
        e.apply()
        return true
    }

    /** Свой номер для уведомления и его нажатия: два сообщения в одну секунду не должны затереть друг друга. */
    private fun nextId(context: Context): Int = synchronized(this) {
        val sp = context.getSharedPreferences("push", Context.MODE_PRIVATE)
        val n = (sp.getInt("next", 0) + 1) % 1_000_000
        sp.edit().putInt("next", n).apply()
        n
    }

    fun show(context: Context, data: Map<String, String>) {
        val prefs = Prefs(context)
        if (!prefs.linked) return       // пришло уже после выхода из аккаунта
        val test = data["test"] == "1"
        val now = System.currentTimeMillis()
        val note = Note(
            id = data["id"]?.toLongOrNull() ?: now, kind = known(data["kind"]), title = data["title"].orEmpty(),
            body = data["body"].orEmpty(), ts = data["ts"]?.toLongOrNull()?.times(1000) ?: now,
            src = data["src"].orEmpty(), ccy = data["ccy"].orEmpty(),
        )
        if (!test) {
            History.of(context.filesDir).add(note)
            arrived.update { it + 1 }
            Widget.poke(context, now = note.kind == RATE)
        }
        val key = data["key"].orEmpty().ifBlank { "n${note.id}" }
        if (!inOrder(context, key, note.id)) return
        if (!prefs.pushOn) return
        if (note.kind in prefs.kindsOff && !test) {
            NoteGroup.cancel(context, key, 0)       // новое скрыто, а прежнее с этим ключом уже устарело
            return
        }
        if (context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return
        val intent = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        if (!test) note.putTo(intent)
        val open = PendingIntent.getActivity(
            context, nextId(context), intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val n = NotificationCompat.Builder(context, note.kind)
            .setSmallIcon(R.drawable.ic_notify)
            .setContentTitle(note.title.ifBlank { context.getString(R.string.app_name) })
            .setContentText(note.body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(note.body))
            .setContentIntent(open)
            .setAutoCancel(true)
            .setGroup(note.kind)
            .setGroupAlertBehavior(NotificationCompat.GROUP_ALERT_CHILDREN)
            .setSilent(data["silent"] == "1")
            .setWhen(note.ts)
            .setShowWhen(true)
            .build()
        val all = PendingIntent.getActivity(
            context, 0, Intent(context, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP), PendingIntent.FLAG_IMMUTABLE,
        )
        val kind = kinds.first { it.id == note.kind }
        NoteGroup.show(context, key, 0, n, R.drawable.ic_notify, "${kind.icon} ${context.getString(kind.title)}", all)
    }
}

/** Код самого Firebase (SERVICE_NOT_AVAILABLE, FIS_AUTH_ERROR…): он лежит в глубине цепочки причин. */
fun rootCause(e: Throwable): String {
    val last = generateSequence(e) { it.cause }.take(10).last()
    return last.message?.take(200) ?: last.javaClass.simpleName
}

private const val EXTRA = "note_"

private fun Note.putTo(i: Intent) {
    i.putExtra(EXTRA + "id", id).putExtra(EXTRA + "kind", kind).putExtra(EXTRA + "title", title)
        .putExtra(EXTRA + "body", body).putExtra(EXTRA + "ts", ts).putExtra(EXTRA + "src", src).putExtra(EXTRA + "ccy", ccy)
}

/** Уведомление, нажатием на которое открыли приложение. */
fun noteFrom(i: Intent): Note? {
    val kind = i.getStringExtra(EXTRA + "kind") ?: return null
    fun s(name: String) = i.getStringExtra(EXTRA + name).orEmpty()
    return Note(i.getLongExtra(EXTRA + "id", 0), kind, s("title"), s("body"), i.getLongExtra(EXTRA + "ts", 0), s("src"), s("ccy"))
}

class PushService : FirebaseMessagingService() {
    override fun onMessageReceived(message: RemoteMessage) {
        PushProbe.arrived(this, message.data["probe"])
        Push.show(this, message.data)
    }

    override fun onNewToken(token: String) {
        if (Prefs(this).linked) Push.syncLater(this)
    }
}
