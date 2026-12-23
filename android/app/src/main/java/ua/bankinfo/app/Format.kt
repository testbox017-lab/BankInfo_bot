package ua.bankinfo.app

import java.math.BigDecimal
import java.math.MathContext
import java.math.RoundingMode
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.log10
import kotlin.math.pow

/* Числа и время пишем так же, как бот: «1 234.50», «▲0.15», время всегда киевское. */

val KYIV: ZoneId = ZoneId.of("Europe/Kyiv")
private const val NBSP = '\u00A0'

fun money(v: BigDecimal, places: Int = 2): String {
    val s = v.setScale(places, RoundingMode.HALF_UP).toPlainString()
    val whole = s.substringBefore('.').removePrefix("-")
    val grouped = whole.reversed().chunked(3).joinToString(NBSP.toString()).reversed()
    val frac = s.substringAfter('.', "")
    return (if (s.startsWith("-")) "-" else "") + grouped + if (frac.isEmpty()) "" else ".$frac"
}

/** Курс: 2 знака, для дешёвых валют (иена) 4. */
fun rateText(v: BigDecimal): String = money(v, if (v.abs() < BigDecimal.ONE) 4 else 2)
fun rateText(v: Double): String = rateText(BigDecimal.valueOf(v))

/** Цена монеты: у дешёвых монет четыре значащие цифры, иначе вместо цены были бы нули. */
fun coinText(v: BigDecimal): String {
    if (v.signum() == 0 || v.abs() >= BigDecimal.ONE) return money(v)
    return v.round(MathContext(4, RoundingMode.HALF_UP)).stripTrailingZeros().toPlainString()
}

/** «▲0.15», «▼0.0021» или null, если курс не изменился или сравнить не с чем. */
fun changeText(v: BigDecimal?, suffix: String = ""): String? {
    if (v == null || v.signum() == 0) return null
    val d = v.abs()
    return (if (v.signum() > 0) "▲" else "▼") + money(d, if (d >= BigDecimal("0.01")) 2 else 4) + suffix
}

private val HM = DateTimeFormatter.ofPattern("HH:mm")
private val DHM = DateTimeFormatter.ofPattern("dd.MM HH:mm")
private val DMY = DateTimeFormatter.ofPattern("dd.MM.yyyy")

/** Время из API → «14:30», не сегодня: «19.12 14:30». */
fun timeText(at: Instant, today: LocalDate = LocalDate.now(KYIV)): String {
    val t = at.atZone(KYIV)
    return t.format(if (t.toLocalDate() == today) HM else DHM)
}

fun timeText(iso: String?): String? =
    iso?.let { s -> runCatching { timeText(OffsetDateTime.parse(s).toInstant()) }.getOrDefault(s) }

/** «2026-12-23» или время с датой → «23.12.2026». */
fun dateText(iso: String): String = runCatching { LocalDate.parse(iso.take(10)).format(DMY) }.getOrDefault(iso)

/** Сумма из поля ввода: «1 000,50» → 1000.50; мусор, ноль и слишком большое → null. */
fun parseAmount(text: String): BigDecimal? {
    val clean = text.filterNot { it.isWhitespace() || it == NBSP }.replace(',', '.')
    if (!Regex("""\d{1,12}(\.\d*)?|\.\d+""").matches(clean)) return null
    return clean.toBigDecimalOrNull()?.takeIf { it.signum() > 0 }
}

/** Пересчёт суммы по курсу банка: [sell] клиент продаёт валюту (курс покупки), [buy] покупает (курс продажи). */
data class Converted(val sell: BigDecimal, val buy: BigDecimal)

/** [inUah]: сумма в гривнах, результат в валюте; иначе сумма в валюте, результат в гривнах. */
fun convert(amount: BigDecimal, buy: BigDecimal, sale: BigDecimal, inUah: Boolean): Converted? {
    if (buy.signum() <= 0 || sale.signum() <= 0) return null
    return if (inUah) Converted(amount.divide(buy, MathContext.DECIMAL64), amount.divide(sale, MathContext.DECIMAL64))
    else Converted(amount * buy, amount * sale)
}

/** Круглые отметки оси от [lo] до [hi], не больше [max] штук. */
fun ticks(lo: Double, hi: Double, max: Int = 5): List<Double> {
    if (!(hi > lo) || max < 2) return listOf(lo)
    val raw = (hi - lo) / max
    val mag = 10.0.pow(floor(log10(raw)))
    val step = listOf(1.0, 2.0, 2.5, 5.0, 10.0).map { it * mag }.first { it >= raw * 0.999 }
    val from = ceil(lo / step - 1e-9).toLong()
    val to = floor(hi / step + 1e-9).toLong()
    return (from..to).map { it * step }
}

/** Курс линии в момент [t]: последний записанный до него (курс держится, пока банк его не сменит). */
fun Line.at(t: Long): Double? {
    val i = points.binarySearchBy(t) { it.t }
    return points.getOrNull(if (i >= 0) i else -i - 2)?.v
}
