package ua.bankinfo.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import java.math.BigDecimal

/** «🔔 Сигналы»: уведомления о курсе, те же, что в боте, и история всех сообщений, пришедших на телефон. */
@Composable
fun AlertsTab(
    api: Api, catalog: Catalog?, history: Boolean, onHistory: (Boolean) -> Unit, onOpen: (Note) -> Unit,
    start: String?, onStarted: () -> Unit, waiting: @Composable () -> Unit,
) {
    Column {
        Chips(listOf(false to stringResource(R.string.alerts_mine), true to stringResource(R.string.history_title)), history, onSelect = onHistory)
        when {
            history -> HistoryList(onOpen)
            catalog == null -> waiting()
            else -> MyAlerts(api, catalog, start, onStarted)
        }
    }
}

@Composable
private fun MyAlerts(api: Api, catalog: Catalog, start: String?, onStarted: () -> Unit) {
    val edit = rememberSettings(api)
    var adding by rememberSaveable { mutableStateOf(false) }
    var remove by remember { mutableStateOf<AlertItem?>(null) }
    val data = edit.data
    fun close() { adding = false; onStarted(); edit.forgetError() }
    val form = adding || start != null
    BackHandler(enabled = form, onBack = ::close)
    if (form && data != null) {
        key(start) { NewAlert(api, catalog, data, edit, start.orEmpty(), ::close) }
        return
    }
    Loader(edit.load) { loaded ->
        val s = data ?: loaded
        edit.error()?.let { ErrorText(it) }
        if (s.alerts.isEmpty()) Text(stringResource(R.string.alerts_empty))
        s.alerts.forEach { a ->
            Card(Modifier.fillMaxWidth()) {
                Row(Modifier.padding(start = 14.dp, top = 4.dp, bottom = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(a.label)
                        if (a.night) Hint(stringResource(R.string.alert_night))
                    }
                    val desc = stringResource(R.string.alert_delete_desc) + ": " + a.label
                    TextButton(onClick = { remove = a }, enabled = !edit.busy, modifier = Modifier.semantics { contentDescription = desc }) {
                        Text("✕")
                    }
                }
            }
        }
        Button(onClick = { edit.forgetError(); adding = true }, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.alert_add)) }
        Hint(stringResource(R.string.alerts_hint))
    }
    remove?.let { a ->
        AlertDialog(
            onDismissRequest = { remove = null },
            title = { Text(stringResource(R.string.alert_delete)) },
            text = { Text(a.label) },
            confirmButton = {
                TextButton(onClick = { remove = null; edit.change { it.deleteAlert(a.id) } }) { Text(stringResource(R.string.yes)) }
            },
            dismissButton = { TextButton(onClick = { remove = null }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

private const val BANK = "bank"
private const val BEST = "best"
private val PERCENTS = listOf("0.5", "1", "2", "5")

/** Новое уведомление на одном экране: за чем следить, что сейчас и порог. [start]: «вид/код», выбранные в «Курсах», или пусто. */
@Composable
private fun NewAlert(api: Api, catalog: Catalog, s: Settings, edit: SettingsEdit, start: String, onClose: () -> Unit) {
    val startKind = start.substringBefore('/')
    val startCode = start.substringAfter('/', "")
    val startWhat = if (s.assets.any { it.kind == startKind }) startKind else BANK
    var what by rememberSaveable { mutableStateOf(startWhat) }
    var savedSource by rememberSaveable { mutableStateOf(startKind.takeIf { k -> catalog.sources.any { it.id == k } } ?: catalog.sources.first().id) }
    var savedBest by rememberSaveable { mutableStateOf(s.best.first().id) }
    var savedCode by rememberSaveable(what) { mutableStateOf(if (what == startWhat) startCode else "") }
    var side by rememberSaveable { mutableStateOf("sale") }
    var pct by rememberSaveable { mutableStateOf(false) }
    var text by rememberSaveable { mutableStateOf("") }

    val source = catalog.sources.firstOrNull { it.id == savedSource } ?: catalog.sources.first()
    val asset = s.assets.firstOrNull { it.kind == what }
    // список валют банка из его же курсов; пока не загрузились, общий
    val own = if (what != BANK) null else rememberLoad(api, "ccys/${source.id}") { it.rates(source.id) }.data
        ?.rates?.map { it.ccy.code }?.ifEmpty { null }
    val codes = when {
        asset != null -> asset.codes
        what == BEST -> s.bestCcys.map { Option(it, it) }
        else -> (own ?: (catalog.compare.map { it.code } + startCode).filter { it.isNotEmpty() }.distinct()).map { Option(it, it) }
    }
    val code = codes.firstOrNull { it.id == savedCode }?.id ?: codes.first().id
    val sided = asset == null && !(what == BANK && source.kind == "official")
    val target = AlertTarget(
        when { asset != null -> asset.kind; what == BEST -> savedBest; else -> source.id }, code, if (sided) side else "sale",
    )
    val now = rememberLoad(api, "value/$target") { it.alertValue(target) }
    val unit = asset?.unit ?: "₴"
    val number = parseAmount(text)
    val percent = pct && what != BEST       // для лучшего курса бот умеет только порог

    LaunchedEffect(target, text, percent) { edit.forgetError() }     // выбрали другое: прежний отказ бота уже не о нём

    Column {
        Chips(
            listOf(BANK to stringResource(R.string.alert_bank), BEST to stringResource(R.string.alert_best)) +
                s.assets.map { it.kind to stringResource(if (it.kind == "metal") R.string.alert_metal else R.string.alert_crypto) },
            what,
        ) { what = it; text = "" }
        if (what == BANK) Chips(catalog.sources.map { it.id to it.short }, source.id) { savedSource = it }
        if (what == BEST) Chips(s.best.map { it.id to it.title }, savedBest) { savedBest = it }
        Chips(codes.map { it.id to it.title }, code) { savedCode = it; text = "" }
        if (sided) Chips(
            listOf("sale", "buy").map {
                it to stringResource(
                    if (what == BEST) (if (it == "sale") R.string.alert_best_sale else R.string.alert_best_buy)
                    else if (it == "sale") R.string.alert_sale else R.string.alert_buy
                )
            },
            side,
        ) { side = it }
        Page {
            Block(stringResource(R.string.alert_when)) {
                now.data?.let { Text(stringResource(R.string.alert_now, "${rateText(it)} $unit"), style = MaterialTheme.typography.titleMedium) }
                LoadError(now)
                if (now.data == null && now.busy) Text(stringResource(R.string.loading))
            }
            if (what != BEST) Chips(
                listOf(false to stringResource(R.string.alert_level), true to stringResource(R.string.alert_pct)), pct, inset = 0.dp,
            ) { pct = it; text = "" }
            OutlinedTextField(
                value = text, onValueChange = { if (it.length <= 14) text = it }, singleLine = true,
                label = { Text(stringResource(if (percent) R.string.alert_pct_hint else R.string.alert_level_hint)) },
                suffix = { Text(if (percent) "%" else unit) }, isError = text.isNotBlank() && number == null,
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                modifier = Modifier.fillMaxWidth().testTag("threshold"),
            )
            if (percent) Chips(PERCENTS.map { it to "$it%" }, text, inset = 0.dp) { text = it }
            if (number != null) alertPlan(number, now.data, percent)?.let { (id, value) -> Text(stringResource(id, value)) }
            edit.error()?.let { ErrorText(it) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onClose, modifier = Modifier.weight(1f)) { Text(stringResource(R.string.cancel)) }
                Button(
                    onClick = {
                        val threshold = number!!.toPlainString() + if (percent) "%" else ""
                        edit.change(onDone = onClose) { it.addAlert(target, threshold) }
                    },
                    enabled = number != null && !edit.busy, modifier = Modifier.weight(1f),
                ) { Text(stringResource(R.string.save)) }
            }
        }
    }
}

/** Что произойдёт с таким порогом: строка-подсказка и число для неё. null: курс ещё не загрузился или уже такой. */
fun alertPlan(number: BigDecimal, now: BigDecimal?, percent: Boolean): Pair<Int, String>? = when {
    percent -> R.string.alert_each to number.stripTrailingZeros().toPlainString()
    now == null || number.compareTo(now) == 0 -> null
    number > now -> R.string.alert_above to rateText(number)
    else -> R.string.alert_below to rateText(number)
}
