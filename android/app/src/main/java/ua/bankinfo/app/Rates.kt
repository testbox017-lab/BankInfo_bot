package ua.bankinfo.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp

const val METALS = "metals"
const val CRYPTO = "crypto"

/** «🏦 Курсы»: банк и вид курса сверху, под ними все валюты банка, металлы НБУ или криптовалюты. */
@Composable
fun RatesTab(api: Api, prefs: Prefs, catalog: Catalog, favourite: String, onAlert: (kind: String, code: String) -> Unit) {
    val known = catalog.sources.map { it.id } + METALS + CRYPTO
    var saved by rememberSaveable { mutableStateOf(prefs.choice("rates", favourite)) }
    val source = saved.takeIf { it in known } ?: known.first()
    val ctx = LocalContext.current
    fun pick(id: String) {
        saved = id
        prefs.choose("rates", id)
        if (id != METALS && id != CRYPTO) {     // виджет показывает последний выбранный банк
            prefs.choose(Widget.CHOICE, id)
            Widget.poke(ctx, now = true)
        }
    }

    val bank = catalog.banks.firstOrNull { b -> b.sources.any { it.id == source } }
    var opened by rememberSaveable { mutableStateOf<String?>(null) }        // валюта, на которую нажали
    val load = if (bank == null) null else rememberLoad(api, source) { it.rates(source) }
    load?.data?.let { d ->
        d.rates.firstOrNull { it.ccy.code == opened }?.let { r ->
            RateScreen(api, prefs, catalog, d, r, onAlert = { onAlert(source, r.ccy.code) }) { opened = null }
            return
        }
    }
    Column {
        Chips(
            catalog.banks.map { it.id to it.title } +
                listOf(METALS to stringResource(R.string.metals), CRYPTO to stringResource(R.string.crypto)),
            bank?.id ?: source,
        ) { id ->
            // тот же вид курса в другом банке, если он там есть
            val kind = bank?.sources?.firstOrNull { it.id == source }?.kind
            val next = catalog.banks.firstOrNull { it.id == id }?.sources
            pick(next?.let { list -> (list.firstOrNull { it.kind == kind } ?: list.first()).id } ?: id)
        }
        if (bank != null && bank.sources.size > 1) Chips(
            bank.sources.map { it.id to stringResource(if (it.kind == "cash") R.string.cash else R.string.card) }, source, onSelect = ::pick,
        )
        when (source) {
            METALS -> Loader(rememberLoad(api, METALS) { it.metals() }) { d -> MetalList(d) { onAlert("metal", it) } }
            CRYPTO -> Loader(rememberLoad(api, CRYPTO) { it.crypto() }) { d -> CoinList(d) { onAlert("crypto", it) } }
            else -> load?.let { l -> Loader(l) { d -> RateList(prefs, d) { opened = it } } }
        }
    }
}

@Composable
private fun RateList(prefs: Prefs, d: Rates, onOpen: (String) -> Unit) {
    if (d.rates.isEmpty()) {
        Text(stringResource(R.string.rates_empty))
        return
    }
    // курс на завтра важнее остального: он виден сразу, пока его не заменит обычный
    if (d.nextDate != null && d.next.isNotEmpty()) Block(stringResource(R.string.nbu_next, dateText(d.nextDate)), accent = true) {
        val main = d.next.filter { it.ccy.code in MAIN }
        RateTable(main.ifEmpty { d.next.take(MAIN.size) }, header = false)
    }
    var mine by remember { mutableStateOf(prefs.choice("my_ccys", "").split(",").filter { it.isNotEmpty() }) }
    var all by rememberSaveable { mutableStateOf(false) }       // показать и остальные
    var choose by rememberSaveable { mutableStateOf(false) }
    val (top, rest) = splitMine(d.rates, mine)
    Block(d.source.title) {
        RateTable(top, header = true, onOpen = onOpen)
        if (rest.isNotEmpty()) {
            TextButton(onClick = { all = !all }) { Text(stringResource(if (all) R.string.ccys_less else R.string.ccys_more, rest.size)) }
            if (all) RateTable(rest, header = false, onOpen = onOpen)
        }
        OutlinedButton(onClick = { choose = true }, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.ccys_mine)) }
    }
    if (choose) MyCurrencies(d.rates.map { it.ccy }, mine, onClose = { choose = false }) {
        mine = it
        prefs.choose("my_ccys", it.joinToString(","))
    }
    DataTime(d.at, d.stale)
    Hint(stringResource(R.string.rates_tap))
    Hint(stringResource(if (d.rates.all { it.single }) R.string.nbu_hint else R.string.rates_hint))
}

/** Свои валюты и остальные, порядок как у банка. Свои не выбраны или у банка их нет: остальных нет, видны все. */
fun splitMine(rates: List<Rate>, mine: List<String>): Pair<List<Rate>, List<Rate>> {
    val (top, rest) = rates.partition { it.ccy.code in mine }
    return if (top.isEmpty()) rates to emptyList() else top to rest
}

/** Выбор своих валют, один на все банки. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MyCurrencies(known: List<Ccy>, mine: List<String>, onClose: () -> Unit, onChange: (List<String>) -> Unit) = AlertDialog(
    onDismissRequest = onClose,
    title = { Text(stringResource(R.string.ccys_mine)) },
    text = {
        Column(Modifier.verticalScroll(rememberScrollState())) {
            Text(stringResource(R.string.ccys_text))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                known.forEach { c ->
                    val on = c.code in mine
                    FilterChip(selected = on, onClick = { onChange(if (on) mine - c.code else mine + c.code) }, label = { Text("${c.flag} ${c.code}") })
                }
            }
        }
    },
    confirmButton = { TextButton(onClick = onClose) { Text(stringResource(R.string.close)) } },
    dismissButton = { if (mine.isNotEmpty()) TextButton(onClick = { onChange(emptyList()) }) { Text(stringResource(R.string.ccys_reset)) } },
)

val MAIN = listOf("USD", "EUR", "PLN", "GBP")

@Composable
fun RateTable(rates: List<Rate>, header: Boolean, onOpen: ((String) -> Unit)? = null) {
    val single = rates.all { it.single }
    if (header) Row(Modifier.fillMaxWidth()) {
        Hint(stringResource(R.string.col_ccy), Modifier.weight(1.3f))
        if (!single) Hint(stringResource(R.string.col_buy), Modifier.weight(1f), TextAlign.End)
        Hint(stringResource(if (single) R.string.col_official else R.string.col_sale), Modifier.weight(1f), TextAlign.End)
    }
    rates.forEachIndexed { i, r ->
        if (i > 0 || header) HorizontalDivider()
        val unit = if (r.base == "UAH") "" else " " + r.base
        Row(
            Modifier.fillMaxWidth().then(if (onOpen == null) Modifier else Modifier.clickable { onOpen(r.ccy.code) }).padding(vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Name("${r.ccy.flag} ${r.ccy.code}", r.ccy.name.takeIf { it != r.ccy.code }, Modifier.weight(1.3f))
            if (!single) Text(rateText(r.buy) + unit, Modifier.weight(1f), style = digits(), textAlign = TextAlign.End)
            Column(Modifier.weight(1f), horizontalAlignment = Alignment.End) {
                Text(rateText(r.sale) + unit, style = digits())
                changeText(r.change)?.let { Hint(it) }
            }
        }
    }
}

@Composable
private fun Name(title: String, sub: String?, modifier: Modifier) = Column(modifier) {
    Text(title, style = MaterialTheme.typography.bodyLarge, fontWeight = FontWeight.Medium)
    sub?.let { Hint(it) }
}

/** Строка металла или монеты: слева название, справа цена и строка под ней. */
@Composable
private fun Priced(title: String, sub: String?, price: String, under: String?, onOpen: () -> Unit) {
    Row(Modifier.fillMaxWidth().clickable(onClick = onOpen).padding(vertical = 4.dp), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
        Name(title, sub, Modifier.weight(1f))
        Column(horizontalAlignment = Alignment.End) {
            Text(price, style = digits())
            under?.let { Hint(it) }
        }
    }
}

@Composable
private fun MetalList(d: Metals, onOpen: (String) -> Unit) {
    if (d.items.isEmpty()) {
        Text(stringResource(R.string.rates_empty))
        return
    }
    Block {
        d.items.forEachIndexed { i, m ->
            if (i > 0) HorizontalDivider()
            Priced(
                m.name.replaceFirstChar { it.uppercase() }, m.code,
                stringResource(R.string.metal_gram, money(m.gram)), stringResource(R.string.metal_ounce, money(m.ounce)),
            ) { onOpen(m.code) }
        }
    }
    DataTime(d.at, d.stale)
    Hint(stringResource(R.string.asset_tap))
    Hint(stringResource(R.string.metals_hint, dateText(d.items.first().date)))
}

@Composable
private fun CoinList(d: Crypto, onOpen: (String) -> Unit) {
    if (d.items.isEmpty()) {
        Text(stringResource(R.string.rates_empty))
        return
    }
    Block {
        d.items.forEachIndexed { i, c ->
            if (i > 0) HorizontalDivider()
            val under = listOfNotNull(c.uah?.let { coinText(it) + " ₴" }, changeText(c.change, "%")).joinToString(" · ")
            Priced(c.code, c.name, "$" + coinText(c.usd), under.ifEmpty { null }) { onOpen(c.code) }
        }
    }
    DataTime(d.at, d.stale)
    Hint(stringResource(R.string.asset_tap))
    Hint(stringResource(R.string.crypto_hint))
}
