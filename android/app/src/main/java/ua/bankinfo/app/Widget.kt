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
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import java.time.Instant

/**
 * Виджет: основные валюты банка, который последним выбрали в «Курсах». Обновляется раз в 30 минут (так часто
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
    override fun onAppWidgetOptionsChanged(context: Context, manager: AppWidgetManager, id: Int, options: Bundle) =
        later { Widget.redraw(context) }
}

object Widget {
    const val ACTION_REFRESH = "ua.bankinfo.app.WIDGET_REFRESH"
    private const val GAP_MS = 5 * 60_000L      // чаще сам не обновляется: батарея
    private const val LOAD_MS = 25_000L         // дольше Android сам остановит обновление

    private fun manager(context: Context) = AppWidgetManager.getInstance(context)
    private fun component(context: Context) = ComponentName(context, RatesWidget::class.java)
    private fun ids(context: Context): IntArray = manager(context).getAppWidgetIds(component(context))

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

    suspend fun refresh(context: Context) {
        if (ids(context).isEmpty()) return
        val prefs = Prefs(context)
        if (!prefs.linked) return disconnected(context)
        store(context).edit().putLong("at", System.currentTimeMillis()).apply()
        val token = prefs.token
        val bank = prefs.choice(CHOICE, "")
        val fresh = try {
            withTimeoutOrNull(LOAD_MS) { load(Session.api(context), prefs) }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
        // пока грузили, телефон отключили или подключили заново либо выбрали другой банк (его загрузка уже идёт)
        if (prefs.token != token || prefs.choice(CHOICE, "") != bank) return
        if (fresh != null) draw(context, fresh, context.getString(R.string.widget_updated, timeText(Instant.now())))
        else redraw(context)
    }

    /** Последние курсы, сохранённые на телефоне, с пометкой, какого они времени. */
    suspend fun redraw(context: Context) {
        if (ids(context).isEmpty()) return
        val prefs = Prefs(context)
        if (!prefs.linked) return disconnected(context)
        val saved = Session.api(context).saved()
        val d = try {
            load(saved, prefs)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            return message(context, R.string.widget_offline)
        }
        draw(context, d, context.getString(R.string.widget_saved, timeText(Instant.ofEpochMilli(saved.savedAt))))
    }

    private suspend fun load(api: Api, prefs: Prefs): Rates =
        api.rates(prefs.choice(CHOICE, "").ifBlank { api.me().favourite })

    // ----- рисование -----

    private fun views(context: Context) = RemoteViews(context.packageName, R.layout.widget).apply {
        val open = Intent(context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val again = Intent(ACTION_REFRESH).setComponent(component(context))
        setOnClickPendingIntent(R.id.w_root, PendingIntent.getActivity(context, 0, open, PendingIntent.FLAG_IMMUTABLE))
        setOnClickPendingIntent(R.id.w_time, PendingIntent.getBroadcast(context, 0, again, PendingIntent.FLAG_IMMUTABLE))
        removeAllViews(R.id.w_rows)
    }

    private fun message(context: Context, text: Int) {
        val v = views(context)
        v.setTextViewText(R.id.w_title, context.getString(R.string.app_name))
        v.setTextViewText(R.id.w_buy, "")
        v.setTextViewText(R.id.w_sale, "")
        v.setViewVisibility(R.id.w_note, View.VISIBLE)
        v.setTextViewText(R.id.w_note, context.getString(text))
        v.setTextViewText(R.id.w_time, context.getString(R.string.widget_retry))
        ids(context).forEach { manager(context).updateAppWidget(it, v) }
    }

    private fun draw(context: Context, d: Rates, time: String) = ids(context).forEach { id ->
        // в вертикальном положении телефона высота виджета приходит как MAX_HEIGHT, в dp
        val height = manager(context).getAppWidgetOptions(id).getInt(AppWidgetManager.OPTION_APPWIDGET_MAX_HEIGHT, 0)
        val rates = widgetRates(d.rates, height)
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
        val stale = if (d.stale) timeText(d.at)?.let { context.getString(R.string.data_stale, it) } else null
        v.setTextViewText(R.id.w_time, stale ?: time)
        manager(context).updateAppWidget(id, v)
    }

    const val CHOICE = "widget"     // банк виджета в Prefs.choice
}

private const val ROW_DP = 23
private const val REST_DP = 58      // заголовок, строка времени и поля

/** Валюты, которые помещаются в виджет высотой [heightDp] (0: неизвестна): сначала основные, до шести. */
fun widgetRates(rates: List<Rate>, heightDp: Int): List<Rate> {
    val fits = if (heightDp <= 0) 3 else ((heightDp - REST_DP) / ROW_DP).coerceIn(1, 6)
    val main = MAIN.mapNotNull { code -> rates.firstOrNull { it.ccy.code == code } }
    return (main + rates.filter { it !in main }).take(fits)
}
