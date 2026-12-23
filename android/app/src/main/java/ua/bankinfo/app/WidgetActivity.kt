package ua.bankinfo.app

import android.app.Activity
import android.appwidget.AppWidgetManager
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp

/** Настройка одного виджета: долгое нажатие на нём или «⚙️ Ещё» → виджеты. */
class WidgetActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val id = intent.getIntExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, AppWidgetManager.INVALID_APPWIDGET_ID)
        val result = Intent().putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, id)
        setResult(Activity.RESULT_CANCELED, result)
        // чужой или уже удалённый виджет настраивать нечего
        if (AppWidgetManager.getInstance(this).getAppWidgetInfo(id)?.provider?.packageName != packageName) return finish()
        setContent {
            val scheme = if (isSystemInDarkTheme()) dynamicDarkColorScheme(this) else dynamicLightColorScheme(this)
            MaterialTheme(colorScheme = scheme) {
                Surface(Modifier.fillMaxSize()) {
                    WidgetSettings(id) { source, codes ->
                        Widget.setUp(this, id, source, codes)
                        setResult(Activity.RESULT_OK, result)
                        finish()
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun WidgetSettings(id: Int, onSave: (String, List<String>) -> Unit) {
    val ctx = LocalContext.current
    val prefs = remember { Prefs(ctx) }
    var source by rememberSaveable { mutableStateOf(Widget.source(ctx, id)) }
    var codes by rememberSaveable { mutableStateOf(Widget.codes(ctx, id)) }
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(R.string.widget_setup), style = MaterialTheme.typography.headlineSmall)
        if (!prefs.linked) {
            Text(stringResource(R.string.widget_not_linked))
            return@Column
        }
        val api = remember { Session.api(ctx) }
        val catalog = rememberLoad(api, "catalog") { it.sources() }
        LoadError(catalog)
        val c = catalog.data
        if (c == null) {
            if (catalog.busy) Text(stringResource(R.string.loading))
            return@Column
        }
        Block(stringResource(R.string.widget_bank)) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                (listOf(
                    "" to stringResource(R.string.widget_follow), Widget.BEST_CASH to stringResource(R.string.widget_best_cash),
                    Widget.BEST_CARD to stringResource(R.string.widget_best_card),
                ) + c.sources.map { it.id to it.short }).forEach { (s, title) ->
                    FilterChip(selected = s == source, onClick = { source = s }, label = { Text(title) })
                }
            }
        }
        // валюты выбранного банка; пока не загрузились, банк «как в Курсах» или сравниваем все банки, общий список
        val own = if (source.isEmpty() || source in Widget.BEST) null else rememberLoad(api, "ccys/$source") { it.rates(source) }.data?.rates?.map { it.ccy.code }
        val known = own?.ifEmpty { null } ?: c.compare.map { it.code }
        val chosen = codes.filter { it in known }
        Block(stringResource(R.string.widget_ccys)) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(selected = chosen.isEmpty(), onClick = { codes = emptyList() }, label = { Text(stringResource(R.string.widget_auto)) })
                known.forEach { code ->
                    val on = code in chosen
                    FilterChip(
                        selected = on, enabled = on || chosen.size < WIDGET_MAX, label = { Text(code) },
                        onClick = { codes = if (on) chosen - code else chosen + code },
                    )
                }
            }
            Hint(stringResource(R.string.widget_fits, WIDGET_MAX))
        }
        Button(onClick = { onSave(source, chosen) }, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.save)) }
    }
}
