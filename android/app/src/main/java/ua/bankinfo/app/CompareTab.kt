package ua.bankinfo.app

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import java.math.BigDecimal

/** «⚖️ Выгода»: одна валюта во всех банках, где выгоднее и пересчёт суммы прямо в таблице. */
@Composable
fun CompareTab(api: Api, prefs: Prefs, catalog: Catalog) {
    val codes = catalog.compare.map { it.code }
    var savedCcy by rememberSaveable { mutableStateOf(prefs.choice("compare_ccy", "USD")) }
    var kind by rememberSaveable { mutableStateOf(prefs.choice("compare_kind", "cash")) }
    var amountText by rememberSaveable { mutableStateOf("100") }
    var inUah by rememberSaveable { mutableStateOf(false) }
    val ccy = savedCcy.takeIf { it in codes } ?: codes.first()

    Column {
        Chips(catalog.compare.map { it.code to "${it.flag} ${it.code}" }, ccy) { savedCcy = it; prefs.choose("compare_ccy", it) }
        Chips(listOf("cash" to stringResource(R.string.cash), "card" to stringResource(R.string.card)), kind) {
            kind = it
            prefs.choose("compare_kind", it)
        }
        Loader(rememberLoad(api, "$ccy/$kind") { it.compare(ccy, kind) }) { d ->
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                OutlinedTextField(
                    value = amountText, onValueChange = { if (it.length <= 16) amountText = it }, singleLine = true,
                    label = { Text(stringResource(R.string.calc_amount)) },
                    isError = amountText.isNotBlank() && parseAmount(amountText) == null,
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal), modifier = Modifier.weight(1f),
                )
                FilterChip(selected = !inUah, onClick = { inUah = false }, label = { Text(ccy) })
                FilterChip(selected = inUah, onClick = { inUah = true }, label = { Text("₴") })
            }
            CompareBody(d, parseAmount(amountText), inUah)
        }
    }
}

@Composable
private fun CompareBody(d: Compare, amount: BigDecimal?, inUah: Boolean) {
    val code = d.ccy.code
    // сумма с её валютой: результат в гривнах, если считаем от валюты, и наоборот
    fun sum(v: BigDecimal) = money(v) + if (inUah) " $code" else " ₴"
    fun banks(ids: Set<String>) = d.rows.filter { it.source.id in ids }.joinToString(", ") { it.bank }

    Block(stringResource(R.string.best_title), accent = true) {
        val b = d.best
        if (b == null) Text(stringResource(R.string.best_none))
        else {
            val c = amount?.let { convert(it, b.sellRate, b.buyRate, inUah) }
            BestLine(
                stringResource(R.string.best_buy, code), banks(b.buyFrom), rateText(b.buyRate),
                c?.let { stringResource(if (inUah) R.string.calc_get else R.string.calc_pay, sum(it.buy)) },
            )
            BestLine(
                stringResource(R.string.best_sell, code), banks(b.sellTo), rateText(b.sellRate),
                c?.let { stringResource(if (inUah) R.string.calc_give else R.string.calc_get, sum(it.sell)) },
            )
        }
        d.nbu?.let { Hint(stringResource(R.string.nbu_line, rateText(it))) }
    }
    Block {
        Row(Modifier.fillMaxWidth()) {
            Hint(stringResource(R.string.col_bank), Modifier.weight(1.1f))
            Hint(stringResource(R.string.col_buy), Modifier.weight(1f), TextAlign.End)
            Hint(stringResource(R.string.col_sale), Modifier.weight(1f), TextAlign.End)
        }
        d.rows.forEach { r ->
            HorizontalDivider()
            val c = if (amount != null && r.buy != null && r.sale != null) convert(amount, r.buy, r.sale, inUah) else null
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1.1f)) {
                    Text(r.bank)
                    if (r.stale) Text(
                        "⚠️ " + stringResource(R.string.row_stale, timeText(r.at).orEmpty()),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error,
                    )
                }
                Cell(r.buy, c?.sell?.let(::sum), r.source.id in d.best?.sellTo.orEmpty(), Modifier.weight(1f))
                Cell(r.sale, c?.buy?.let(::sum), r.source.id in d.best?.buyFrom.orEmpty(), Modifier.weight(1f))
            }
        }
    }
    if (amount != null) Hint(stringResource(if (inUah) R.string.calc_uah_need else R.string.calc_sell_need))
    Hint(stringResource(R.string.compare_hint))
}

@Composable
private fun BestLine(title: String, banks: String, rate: String, sum: String?) = Column {
    Text(title, style = MaterialTheme.typography.bodyMedium)
    Text(stringResource(R.string.best_rate, banks, rate), fontWeight = FontWeight.Bold)
    sum?.let { Text(it, style = MaterialTheme.typography.bodyMedium) }
}

@Composable
private fun Cell(rate: BigDecimal?, sum: String?, best: Boolean, modifier: Modifier) = Column(modifier, horizontalAlignment = Alignment.End) {
    Text(
        if (rate == null) "—" else (if (best) "✅ " else "") + rateText(rate),
        style = digits(), fontWeight = if (best) FontWeight.Bold else null,
    )
    sum?.let { Hint(it, align = TextAlign.End) }
}
