package ua.bankinfo.app

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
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
fun RatesTab(api: Api, prefs: Prefs, catalog: Catalog, favourite: String) {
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
            METALS -> Loader(rememberLoad(api, METALS) { it.metals() }) { MetalList(it) }
            CRYPTO -> Loader(rememberLoad(api, CRYPTO) { it.crypto() }) { CoinList(it) }
            else -> Loader(rememberLoad(api, source) { it.rates(source) }) { RateList(it) }
        }
    }
}

@Composable
private fun RateList(d: Rates) {
    if (d.rates.isEmpty()) {
        Text(stringResource(R.string.rates_empty))
        return
    }
    // курс на завтра важнее остального: он виден сразу, пока его не заменит обычный
    if (d.nextDate != null && d.next.isNotEmpty()) Block(stringResource(R.string.nbu_next, dateText(d.nextDate)), accent = true) {
        val main = d.next.filter { it.ccy.code in MAIN }
        RateTable(main.ifEmpty { d.next.take(MAIN.size) }, header = false)
    }
    Block(d.source.title) { RateTable(d.rates, header = true) }
    DataTime(d.at, d.stale)
    Hint(stringResource(if (d.rates.all { it.single }) R.string.nbu_hint else R.string.rates_hint))
}

val MAIN = listOf("USD", "EUR", "PLN", "GBP")

@Composable
private fun RateTable(rates: List<Rate>, header: Boolean) {
    val single = rates.all { it.single }
    if (header) Row(Modifier.fillMaxWidth()) {
        Hint(stringResource(R.string.col_ccy), Modifier.weight(1.3f))
        if (!single) Hint(stringResource(R.string.col_buy), Modifier.weight(1f), TextAlign.End)
        Hint(stringResource(if (single) R.string.col_official else R.string.col_sale), Modifier.weight(1f), TextAlign.End)
    }
    rates.forEachIndexed { i, r ->
        if (i > 0 || header) HorizontalDivider()
        val unit = if (r.base == "UAH") "" else " " + r.base
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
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
private fun Priced(title: String, sub: String?, price: String, under: String?) {
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
        Name(title, sub, Modifier.weight(1f))
        Column(horizontalAlignment = Alignment.End) {
            Text(price, style = digits())
            under?.let { Hint(it) }
        }
    }
}

@Composable
private fun MetalList(d: Metals) {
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
            )
        }
    }
    DataTime(d.at, d.stale)
    Hint(stringResource(R.string.metals_hint, dateText(d.items.first().date)))
}

@Composable
private fun CoinList(d: Crypto) {
    if (d.items.isEmpty()) {
        Text(stringResource(R.string.rates_empty))
        return
    }
    Block {
        d.items.forEachIndexed { i, c ->
            if (i > 0) HorizontalDivider()
            val under = listOfNotNull(c.uah?.let { coinText(it) + " ₴" }, changeText(c.change, "%")).joinToString(" · ")
            Priced(c.code, c.name, "$" + coinText(c.usd), under.ifEmpty { null })
        }
    }
    DataTime(d.at, d.stale)
    Hint(stringResource(R.string.crypto_hint))
}
