package ua.bankinfo.app

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import java.math.BigDecimal
import java.time.Instant
import java.time.format.DateTimeFormatter

private const val ALL_CASH = "all_cash"
private const val ALL_CARD = "all_card"

/** «📈 Графики»: один банк (покупка и продажа) или продажа во всех банках сразу. Линии рисует телефон. */
@Composable
fun ChartsTab(api: Api, prefs: Prefs, catalog: Catalog) {
    val all = listOf(ALL_CASH, ALL_CARD)
    val common = catalog.compare.map { it.code }
    var savedSource by rememberSaveable { mutableStateOf(prefs.choice("chart_source", ALL_CASH)) }
    var savedCcy by rememberSaveable { mutableStateOf(prefs.choice("chart_ccy", "USD")) }
    var savedDays by rememberSaveable { mutableStateOf(prefs.choice("chart_days", "30")) }
    val source = savedSource.takeIf { s -> s in all || catalog.sources.any { it.id == s } } ?: ALL_CASH
    val days = savedDays.toIntOrNull()?.takeIf { it in catalog.periods } ?: catalog.periods.first()

    // у банка свой список валют: берём его курсы, для всех банков общий список сравнения
    val own = if (source in all) null else rememberLoad(api, "ccys/$source") { it.rates(source) }.data
        ?.rates?.filter { it.base == "UAH" }?.map { it.ccy.code }?.ifEmpty { null }
    val codes = own ?: common
    val ccy = savedCcy.takeIf { it in codes } ?: codes.first()

    Column {
        Chips(
            listOf(ALL_CASH to stringResource(R.string.all_cash), ALL_CARD to stringResource(R.string.all_card)) +
                catalog.sources.map { it.id to it.short },
            source,
        ) { savedSource = it; prefs.choose("chart_source", it) }
        Chips(codes.map { it to it }, ccy) { savedCcy = it; prefs.choose("chart_ccy", it) }
        Periods(catalog, days) { savedDays = it.toString(); prefs.choose("chart_days", it.toString()) }
        Loader(rememberLoad(api, "chart/$source/$ccy/$days") { it.chart(source, ccy, days) }) { d ->
            val title = if (source in all) stringResource(R.string.chart_all_title, ccy)
            else (catalog.sources.first { it.id == source }.title + ", " + ccy).let { stringResource(R.string.chart_one_title, it) }
            // цвет закреплён за банком: он не меняется, если у другого банка в этот раз нет истории
            val slots = if (source !in all) emptyList() else catalog.sources
                .filter { it.kind == if (source == ALL_CASH) "cash" else "card" }
                .map { s -> catalog.banks.first { it.id == s.bank }.title }
            ChartCard(d, title, slots, rememberMarks(api, source, ccy))
        }
    }
}

@Composable
fun Periods(catalog: Catalog, days: Int, onSelect: (Int) -> Unit) = Chips(
    catalog.periods.map { it to if (it == 365) stringResource(R.string.year) else stringResource(R.string.days, it) }, days, onSelect = onSelect,
)

/** Пороги моих уведомлений для этого графика. У «всех банков» на графике продажа, поэтому и пороги только продажи. */
@Composable
fun rememberMarks(api: Api, source: String, ccy: String): List<BigDecimal> {
    val alerts = rememberLoad(api, "settings") { it.settings() }.data?.alerts.orEmpty()
    return marksOf(alerts, source, ccy)
}

fun marksOf(alerts: List<AlertItem>, source: String, ccy: String): List<BigDecimal> {
    val kind = when (source) { ALL_CASH -> "best_cash"; ALL_CARD -> "best_card"; else -> source }
    return alerts.filter { it.kind == kind && it.ccy == ccy && (kind == source || it.side == "sale") }
        .mapNotNull { it.target }.distinctBy { it.stripTrailingZeros() }.sorted()
}

/** Границы графика вместе с порогами. Далёкий порог не входит: ради него линия курса сплющилась бы. */
fun plotRange(low: Double, high: Double, marks: List<Double>): Pair<Double, Double> {
    val room = maxOf((high - low) * 1.5, high * 0.02)
    val near = marks.filter { it >= low - room && it <= high + room }
    return minOf(low, near.minOrNull() ?: low) to maxOf(high, near.maxOrNull() ?: high)
}

// Восемь цветов различимы и при дальтонизме; порядок не менять (светлая и тёмная тема)
private val LIGHT = listOf(0xFF257DE0, 0xFFF47230, 0xFF00B894, 0xFFF2A600, 0xFFEE7FAC, 0xFF008A17, 0xFF6A4CE2, 0xFFEC4647).map { Color(it) }
private val DARK = listOf(0xFF338CED, 0xFFE76624, 0xFF00A888, 0xFFD28E05, 0xFFE24D8B, 0xFF0AAC23, 0xFF9887EF, 0xFFEB6263).map { Color(it) }

@Composable
fun ChartCard(d: Chart, title: String, slots: List<String>, marks: List<BigDecimal> = emptyList()) {
    var hidden by rememberSaveable(d.source) { mutableStateOf(emptyList<String>()) }
    var at by remember(d.source, d.ccy, d.days) { mutableStateOf<Long?>(null) }
    val palette = if (isSystemInDarkTheme()) DARK else LIGHT
    fun color(i: Int): Color = palette[(slots.indexOf(d.lines[i].label).takeIf { it >= 0 } ?: i) % palette.size]

    Block(title) {
        if (d.lines.isEmpty()) {
            Text(stringResource(R.string.chart_empty))
        } else {
            val shown = d.lines.indices.filter { d.lines[it].label !in hidden }.ifEmpty { d.lines.indices.toList() }
            val time = at?.coerceIn(d.start, d.end)
            Text(
                time?.let { timeText(Instant.ofEpochSecond(it)) } ?: stringResource(R.string.chart_now),
                style = MaterialTheme.typography.bodyMedium, fontWeight = FontWeight.Medium,
            )
            val values = shown.flatMap { d.lines[it].points }.map { it.v }
            val range = plotRange(values.min(), values.max(), marks.map { it.toDouble() })
            Plot(d, shown.map { d.lines[it] to color(it) }, range, marks.map { it.toDouble() }.filter { it in range.first..range.second }, time) { at = it }
            d.lines.forEachIndexed { i, line ->
                val on = i in shown
                val value = (if (time == null) line.points.lastOrNull()?.v else line.at(time))?.let { rateText(it) } ?: "—"
                Row(
                    Modifier.fillMaxWidth().heightIn(min = if (d.lines.size > 2) 36.dp else 24.dp)
                        .then(if (d.lines.size < 2) Modifier else Modifier.clickable {
                            hidden = if (line.label in hidden) hidden - line.label else hidden + line.label
                        })
                        .alpha(if (on) 1f else 0.45f),
                    Arrangement.spacedBy(8.dp), Alignment.CenterVertically,
                ) {
                    Canvas(Modifier.size(14.dp, 4.dp)) { drawRoundRect(color(i), cornerRadius = CornerRadius(size.height / 2)) }
                    Text(line.label, Modifier.weight(1f), textDecoration = if (on) null else TextDecoration.LineThrough)
                    Text(value, style = digits())
                }
            }
            marks.forEach { m ->
                val off = m.toDouble() !in range.first..range.second
                Hint(stringResource(if (off) R.string.chart_mark_off else R.string.chart_mark, rateText(m)))
            }
            Hint(stringResource(R.string.chart_range, rateText(values.min()), rateText(values.max())))
            Hint(stringResource(R.string.chart_tap))
            if (d.lines.size > 1 && slots.isNotEmpty()) Hint(stringResource(R.string.chart_legend_tap))
        }
        d.since?.let { Hint(stringResource(R.string.chart_since, dateText(it))) }
    }
}

private val DAY = DateTimeFormatter.ofPattern("dd.MM")
private val MONTH = DateTimeFormatter.ofPattern("MM.yy")

/** Линии ступенями: курс держится, пока банк его не сменит. Касание ставит отметку времени. */
@Composable
private fun Plot(
    d: Chart, lines: List<Pair<Line, Color>>, range: Pair<Double, Double>, levels: List<Double>, at: Long?, onAt: (Long) -> Unit,
) {
    val measurer = rememberTextMeasurer()
    val ink = MaterialTheme.colorScheme.onSurface
    val muted = MaterialTheme.colorScheme.onSurfaceVariant
    val grid = MaterialTheme.colorScheme.outlineVariant
    val surface = MaterialTheme.colorScheme.surfaceContainerHighest
    val style = digits(MaterialTheme.typography.labelSmall).copy(color = muted)

    val (low, high) = range
    // у ровной линии всё равно нужен запас сверху и снизу
    val pad = maxOf((high - low) * 0.08, high * 0.0005)
    val marks = ticks(low - pad, high + pad)
    val places = if (high < 1) 4 else 2
    val labels = marks.map { measurer.measure(money(it.toBigDecimal(), places), style) }
    val axis = labels.maxOfOrNull { it.size.width } ?: 0
    val desc = stringResource(R.string.chart_desc, d.ccy, d.days, rateText(low), rateText(high))
    val span = (d.end - d.start).coerceAtLeast(1)

    Canvas(
        Modifier.fillMaxWidth().height(240.dp).testTag("plot").semantics { contentDescription = desc }
            .pointerInput(d, axis) {
                val gap = 6.dp.toPx()
                detectTapGestures { p -> onAt(d.start + (((p.x - axis - gap) / (size.width - axis - gap)).coerceIn(0f, 1f) * span).toLong()) }
            }
            .pointerInput(d, axis) {
                val gap = 6.dp.toPx()
                detectHorizontalDragGestures { change, _ ->
                    change.consume()
                    onAt(d.start + (((change.position.x - axis - gap) / (size.width - axis - gap)).coerceIn(0f, 1f) * span).toLong())
                }
            },
    ) {
        val left = axis + 6.dp.toPx()
        val top = 6.dp.toPx()
        val bottom = size.height - 20.dp.toPx()
        fun x(t: Long) = left + (size.width - left) * ((t - d.start).toFloat() / span).coerceIn(0f, 1f)
        fun y(v: Double) = (bottom - (bottom - top) * ((v - low + pad) / (high - low + 2 * pad))).toFloat()

        marks.forEachIndexed { i, v ->
            drawLine(grid, Offset(left, y(v)), Offset(size.width, y(v)), 1.dp.toPx())
            drawText(labels[i], topLeft = Offset((axis - labels[i].size.width).toFloat(), y(v) - labels[i].size.height / 2))
        }
        for (i in 0..3) {
            val t = d.start + span * i / 3
            val text = measurer.measure(Instant.ofEpochSecond(t).atZone(KYIV).format(if (d.days > 180) MONTH else DAY), style)
            drawText(text, topLeft = Offset((x(t) - text.size.width / 2).coerceIn(left, size.width - text.size.width), bottom + 5.dp.toPx()))
        }
        lines.forEach { (line, color) ->
            if (line.points.isEmpty()) return@forEach
            val path = Path()
            line.points.forEachIndexed { i, p ->
                if (i == 0) path.moveTo(x(p.t), y(p.v))
                else {
                    path.lineTo(x(p.t), y(line.points[i - 1].v))
                    path.lineTo(x(p.t), y(p.v))
                }
            }
            path.lineTo(x(d.end), y(line.points.last().v))      // последний курс действует и сейчас
            drawPath(path, color, style = Stroke(2.dp.toPx(), cap = StrokeCap.Round, join = StrokeJoin.Round))
        }
        levels.forEach { m ->     // порог уведомления: штриховая линия
            drawLine(ink, Offset(left, y(m)), Offset(size.width, y(m)), 1.5.dp.toPx(), pathEffect = PathEffect.dashPathEffect(floatArrayOf(6.dp.toPx(), 5.dp.toPx())))
        }
        if (at != null) {
            drawLine(ink.copy(alpha = 0.5f), Offset(x(at), top), Offset(x(at), bottom), 1.dp.toPx())
            lines.forEach { (line, color) ->
                line.at(at)?.let { v ->
                    drawCircle(surface, 6.dp.toPx(), Offset(x(at), y(v)))      // ободок цвета карточки: точки не сливаются
                    drawCircle(color, 4.dp.toPx(), Offset(x(at), y(v)))
                }
            }
        }
    }
}
