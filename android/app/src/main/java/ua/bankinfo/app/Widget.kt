package ua.bankinfo.app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.view.View
import android.widget.RemoteViews
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.time.Instant

/**
 * Виджет: валюты банка. Банк и валюты у каждого виджета свои (WidgetActivity), без настройки это последний
 * выбранный в «Курсах» банк и его основные валюты. Обновляется раз в 30 минут (так часто
 * позволяет Android), при открытии приложения, после push и по нажатию на строку времени. Своих таймеров нет.
 */
class RatesWidget : AppWidgetProvider() {
    /** Работа в фоне: Android ждёт её, пока не вызван finish. */
    private fun later(block: suspend () -> Unit) {
        val done = goAsync()
        Push.scope.launch {
            try {
                block()
            } finally {
                done?.finish()
            }
        }
    }

    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Widget.ACTION_REFRESH) later {
            Widget.showLoading(context)
            Widget.refresh(context)
        } else super.onReceive(context, intent)
    }

    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) = later { Widget.refresh(context) }

    /** Изменили размер: помещается другое число валют, сеть для этого не нужна. */
    override fun onDeleted(context: Context, ids: IntArray) = ids.forEach { Widget.forget(context, it) }

    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) =
        later { Widget.redraw(context) }
}

object Widget {
    const val ACTION_REFRESH = "ua.bankinfo.app.WIDGET_REFRESH"
    private const val GAP_MS = 5 * 60_000L      // чаще сам не обновляется: батарея
    private const val LOAD_MS = 25_000L         // дольше Android сам остановит обновление

    private fun manager(context: Context) = AppWidgetManager.getInstance(context)
    private fun component(context: Context) = ComponentName(context, RatesWidget::class.java)
    fun ids(context: Context): IntArray = manager(context).getAppWidgetIds(component(context))

    /** Окно Android «добавить виджет на главный экран». false: оболочка этого не умеет. */
    fun pin(context: Context): Boolean = manager(context).isRequestPinAppWidgetSupported &&
        manager(context).requestPinAppWidget(component(context), null, null)

    /** Открыли приложение или пришёл push. [now]: не ждать, пока пройдёт [GAP_MS]. */
    fun poke(context: Context, now: Boolean = false) {
        val app = context.applicationContext
        if (ids(app).isEmpty()) return
        if (!now && System.currentTimeMillis() - store(app).getLong("at", 0) < GAP_MS) return
        Push.scope.launch { refresh(app) }
    }

    /** Телефон отключили от бота: курсы с экрана убираем сразу. */
    fun disconnected(context: Context) = message(context, R.string.widget_not_linked)

    fun showLoading(context: Context) {
        val v = RemoteViews(context.packageName, R.layout.widget)
        v.setTextViewText(R.id.w_time, "🔄 " + context.getString(R.string.loading))
        ids(context).forEach { manager(context).partiallyUpdateAppWidget(it, v) }
    }

    private fun store(context: Context) = context.getSharedPreferences("widget", Context.MODE_PRIVATE)

    // ----- настройка каждого виджета -----

    /** Источник курсов, выбранный для виджета; пусто: как в «Курсах». */
    fun source(context: Context, id: Int): String = store(context).getString("source_$id", null).orEmpty()

    /** Валюты, выбранные для виджета; пусто: основные. */
    fun codes(context: Context, id: Int): List<String> =
        store(context).getString("codes_$id", null).orEmpty().split(",").filter { it.isNotEmpty() }

    /** Банк, который виджет показывал последним: подпись в списке виджетов. */
    fun title(context: Context, id: Int): String = store(context).getString("title_$id", null).orEmpty()

    fun setUp(context: Context, id: Int, source: String, codes: List<String>) {
        store(context).edit().putString("source_$id", source).putString("codes_$id", codes.joinToString(",")).apply()
        poke(context, now = true)
    }

    fun forget(context: Context, id: Int) =
        store(context).edit().remove("source_$id").remove("codes_$id").remove("title_$id").apply()

    private fun actual(context: Context, id: Int) = source(context, id).ifEmpty { Prefs(context).choice(CHOICE, "") }

    suspend fun refresh(context: Context) {
        if (ids(context).isEmpty()) return
        val prefs = Prefs(context)
        if (!prefs.linked) return disconnected(context)
        store(context).edit().putLong("at", System.currentTimeMillis()).apply()
        val token = prefs.token
        // виджеты одного банка обновляет один запрос; банки загружаются сразу все, предел времени общий
        coroutineScope {
            ids(context).groupBy { actual(context, it) }.forEach { (source, ids) ->
                launch {
                    val fresh = try {
                        withTimeoutOrNull(LOAD_MS) { load(Session.api(context), source) }
                    } catch (e: CancellationException) {
                        throw e
                    } catch (_: Exception) {
                        null
                    }
                    // пока грузили, телефон отключили или подключили заново либо выбрали другой банк (его загрузка уже идёт)
                    if (prefs.token != token) return@launch
                    val still = ids.filter { actual(context, it) == source }
                    if (fresh != null) draw(context, still, fresh, context.getString(R.string.widget_updated, timeText(Instant.now())))
                    else last(context, still, source)
                }
            }
        }
    }

    /** Без сети: другой размер виджета или другие валюты. */
    suspend fun redraw(context: Context) {
        if (ids(context).isEmpty()) return
        if (!Prefs(context).linked) return disconnected(context)
        ids(context).groupBy { actual(context, it) }.forEach { (source, ids) -> last(context, ids, source) }
    }

    /** Последние курсы, сохранённые на телефоне, с пометкой, какого они времени. */
    private suspend fun last(context: Context, ids: List<Int>, source: String) {
        val saved = Session.api(context).saved()
        val d = try {
            load(saved, source)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            return message(context, R.string.widget_offline, ids)
        }
        draw(context, ids, d, context.getString(R.string.widget_saved, timeText(Instant.ofEpochMilli(saved.savedAt))))
    }

    private suspend fun load(api: Api, source: String): Rates = api.rates(source.ifBlank { api.me().favourite })

    // ----- рисование -----

    private fun views(context: Context) = RemoteViews(context.packageName, R.layout.widget).apply {
        val open = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val again = Intent(ACTION_REFRESH).setComponent(component(context))
        setOnClickPendingIntent(R.id.w_root, PendingIntent.getActivity(context, 0, open, PendingIntent.FLAG_IMMUTABLE))
        setOnClickPendingIntent(R.id.w_time, PendingIntent.getBroadcast(context, 0, again, PendingIntent.FLAG_IMMUTABLE))
        removeAllViews(R.id.w_rows)
    }

    private fun message(context: Context, text: Int, ids: List<Int> = ids(context).toList()) {
        val v = views(context)
        v.setTextViewText(R.id.w_title, context.getString(R.string.app_name))
        v.setTextViewText(R.id.w_buy, "")
        v.setTextViewText(R.id.w_sale, "")
        v.setViewVisibility(R.id.w_note, View.VISIBLE)
        v.setTextViewText(R.id.w_note, context.getString(text))
        v.setTextViewText(R.id.w_time, context.getString(R.string.widget_retry))
        ids.forEach { manager(context).updateAppWidget(it, v) }
    }

    private fun draw(context: Context, ids: List<Int>, d: Rates, time: String) = ids.forEach { id ->
        // в вертикальном положении телефона высота виджета приходит как MAX_HEIGHT, в dp
        val height = manager(context).getAppWidgetOptions(id).getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 0)
        val rates = widgetRates(d.rates, height, codes(context, id))
        val single = rates.all { it.single }
        val v = views(context)
        v.setTextViewText(R.id.w_title, d.source.title)
        v.setTextViewText(R.id.w_buy, if (single) "" else context.getString(R.string.col_buy))
        v.setTextViewText(R.id.w_sale, context.getString(if (single) R.string.col_official else R.string.col_sale))
        v.setViewVisibility(R.id.w_note, if (rates.isEmpty()) View.VISIBLE else View.GONE)
        if (rates.isEmpty()) v.setTextViewText(R.id.w_note, context.getString(R.string.rates_empty))
        rates.forEach { r ->
            val row = RemoteViews(context.packageName, R.layout.widget_row)
            row.setTextViewText(R.id.r_name, "${r.ccy.flag} ${r.ccy.code}")
            row.setTextViewText(R.id.r_change, changeText(r.change).orEmpty())
            row.setTextViewText(R.id.r_buy, if (r.single) "" else rateText(r.buy))
            row.setTextViewText(R.id.r_sale, rateText(r.sale))
            v.addView(R.id.w_rows, row)
        }
        store(context).edit().putString("title_$id", d.source.title).apply()
        val stale = if (d.stale) timeText(d.at)?.let { context.getString(R.string.data_stale, it) } else null
        v.setTextViewText(R.id.w_time, stale ?: time)
        manager(context).updateAppWidget(id, v)
    }

    const val CHOICE = "widget"     // банк виджета в Prefs.choice
}

private const val ROW_DP = 23
private const val REST_DP = 58      // заголовок, строка времени и поля

const val WIDGET_MAX = 6

/** Валюты, которые помещаются в виджет высотой [heightDp] (0: неизвестна): выбранные [codes], а без выбора сначала основные. */
fun widgetRates(rates: List<Rate>, heightDp: Int, codes: List<String> = emptyList()): List<Rate> {
    val fits = if (heightDp <= 0) 3 else ((heightDp - REST_DP) / ROW_DP).coerceIn(1, WIDGET_MAX)
    val own = rates.filter { it.ccy.code in codes }
    val main = MAIN.mapNotNull { code -> rates.firstOrNull { it.ccy.code == code } }
    val all = main + rates.filter { it !in main }
    // выбранных валют у этого банка нет: показываем основные, а не пустой виджет
    return all.filter { it in own || own.isEmpty() }.take(fits)
}
