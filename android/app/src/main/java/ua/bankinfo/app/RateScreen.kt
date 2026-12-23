package ua.bankinfo.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource

/** Одна валюта банка, открытая нажатием в «Курсах»: курс, график и новое уведомление о ней. */
@Composable
fun RateScreen(api: Api, prefs: Prefs, catalog: Catalog, d: Rates, r: Rate, onAlert: () -> Unit, onBack: () -> Unit) {
    val code = r.ccy.code
    val days0 = prefs.choice("chart_days", "30").toIntOrNull()?.takeIf { it in catalog.periods } ?: catalog.periods.first()
    var days by rememberSaveable { mutableStateOf(days0) }
    BackHandler(onBack = onBack)
    Column {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            TextButton(onClick = onBack) { Text(stringResource(R.string.back)) }
        }
        // график есть только для курсов в гривне
        val chart = if (r.base != "UAH") null
        else rememberLoad(api, "chart/${d.source.id}/$code/$days") { it.chart(d.source.id, code, days) }
        Page {
            Block("${r.ccy.flag} $code · ${d.source.title}") {
                RateTable(listOf(r), header = true)
                Button(onClick = onAlert, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.rate_alert)) }
                DataTime(d.at, d.stale)
            }
            if (chart != null) {
                Periods(catalog, days) { days = it; prefs.choose("chart_days", it.toString()) }
                LoadError(chart)
                val c = chart.data
                if (c != null) ChartCard(c, stringResource(R.string.chart_one_title, code), emptyList(), rememberMarks(api, d.source.id, code))
                else if (chart.busy) Text(stringResource(R.string.loading))
            }
        }
    }
}
