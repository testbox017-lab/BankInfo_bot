package ua.bankinfo.app

import org.json.JSONArray
import org.json.JSONObject
import java.math.BigDecimal

/*
 * Ответы API (bot/api.py) как данные экранов. Курсы приходят строками и считаются в BigDecimal,
 * точки графика числами.
 */

data class Me(val device: String, val version: String, val favourite: String)

data class Src(val id: String, val title: String, val short: String, val bank: String, val kind: String, val reference: Boolean)
data class Bank(val id: String, val title: String, val sources: List<Src>)
data class Ccy(val code: String, val name: String, val flag: String)
data class Catalog(val banks: List<Bank>, val compare: List<Ccy>, val periods: List<Int>) {
    val sources: List<Src> get() = banks.flatMap { it.sources }
}

data class Rate(val ccy: Ccy, val base: String, val buy: BigDecimal, val sale: BigDecimal, val change: BigDecimal?) {
    /** Один курс без покупки и продажи (НБУ). */
    val single: Boolean get() = buy.compareTo(sale) == 0
}
data class Rates(
    val source: Src, val at: String?, val stale: Boolean, val rates: List<Rate>,
    val nextDate: String?, val next: List<Rate>,
)

data class Row(val source: Src, val bank: String, val buy: BigDecimal?, val sale: BigDecimal?, val at: String?, val stale: Boolean)
data class Best(val buyFrom: Set<String>, val buyRate: BigDecimal, val sellTo: Set<String>, val sellRate: BigDecimal)
data class Compare(val ccy: Ccy, val nbu: BigDecimal?, val rows: List<Row>, val best: Best?)

data class Metal(val code: String, val name: String, val ounce: BigDecimal, val gram: BigDecimal, val date: String)
data class Metals(val at: String?, val stale: Boolean, val items: List<Metal>)
data class Coin(val code: String, val name: String, val usd: BigDecimal, val uah: BigDecimal?, val change: BigDecimal?)
data class Crypto(val at: String?, val stale: Boolean, val items: List<Coin>)

data class Point(val t: Long, val v: Double)
data class Line(val label: String, val points: List<Point>)
data class Chart(val source: String, val ccy: String, val days: Int, val start: Long, val end: Long, val since: String?, val lines: List<Line>)

private fun <T> JSONArray.list(f: (JSONObject) -> T): List<T> = (0 until length()).map { f(getJSONObject(it)) }
private fun JSONArray.strings(): Set<String> = (0 until length()).map { getString(it) }.toSet()
private fun JSONObject.str(name: String): String? = if (isNull(name)) null else getString(name)
private fun JSONObject.dec(name: String): BigDecimal? = str(name)?.let { BigDecimal(it) }

fun parseMe(o: JSONObject) = Me(o.optString("device"), o.optString("version"), o.optString("favourite"))

private fun src(o: JSONObject) = Src(
    o.getString("id"), o.getString("title"), o.getString("short"), o.getString("bank"), o.getString("kind"),
    o.optBoolean("reference"),
)

private fun ccy(o: JSONObject) = Ccy(o.getString("ccy"), o.optString("name"), o.optString("flag"))

fun parseCatalog(o: JSONObject) = Catalog(
    o.getJSONArray("banks").list { b -> Bank(b.getString("id"), b.getString("title"), b.getJSONArray("sources").list(::src)) },
    o.getJSONArray("compare").list(::ccy),
    o.getJSONArray("periods").let { a -> (0 until a.length()).map { a.getInt(it) } },
)

private fun rate(o: JSONObject) = Rate(
    ccy(o), o.getString("base"), BigDecimal(o.getString("buy")), BigDecimal(o.getString("sale")), o.dec("change"),
)

fun parseRates(o: JSONObject): Rates {
    val next = o.optJSONObject("next")
    return Rates(
        src(o.getJSONObject("source")), o.str("updated_at"), o.optBoolean("stale"), o.getJSONArray("rates").list(::rate),
        next?.getString("date"), next?.getJSONArray("rates")?.list(::rate).orEmpty(),
    )
}

fun parseCompare(o: JSONObject) = Compare(
    ccy(o), o.dec("nbu"),
    o.getJSONArray("rows").list { r ->
        Row(src(r.getJSONObject("source")), r.getString("bank_title"), r.dec("buy"), r.dec("sale"), r.str("updated_at"), r.optBoolean("stale"))
    },
    o.optJSONObject("best")?.let { b ->
        Best(
            b.getJSONArray("buy_from").strings(), BigDecimal(b.getString("buy_rate")),
            b.getJSONArray("sell_to").strings(), BigDecimal(b.getString("sell_rate")),
        )
    },
)

fun parseMetals(o: JSONObject) = Metals(o.str("updated_at"), o.optBoolean("stale"), o.getJSONArray("metals").list { m ->
    Metal(m.getString("code"), m.getString("name"), BigDecimal(m.getString("ounce")), BigDecimal(m.getString("gram")), m.getString("date"))
})

fun parseCrypto(o: JSONObject) = Crypto(o.str("updated_at"), o.optBoolean("stale"), o.getJSONArray("coins").list { c ->
    Coin(c.getString("code"), c.getString("name"), BigDecimal(c.getString("usd")), c.dec("uah"), c.dec("change_24h"))
})

fun parseChart(o: JSONObject) = Chart(
    o.getString("source"), o.getString("ccy"), o.getInt("days"), o.getLong("start"), o.getLong("end"), o.str("since"),
    o.getJSONArray("series").list { s ->
        val p = s.getJSONArray("points")
        Line(s.getString("label"), (0 until p.length()).map { i -> p.getJSONArray(i).let { Point(it.getLong(0), it.getDouble(1)) } })
    },
)
