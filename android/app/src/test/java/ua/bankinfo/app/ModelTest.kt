package ua.bankinfo.app

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.math.BigDecimal

/** Разбор ответов бота. Образцы в resources/api сняты с настоящего bot/api.py: поменяли API, снимите новые. */
class ModelTest {
    private fun sample(name: String) = JSONObject(javaClass.getResource("/api/$name.json")!!.readText())

    @Test fun catalog() {
        val c = parseCatalog(sample("sources"))
        assertEquals(9, c.banks.size)
        assertEquals(listOf("cash", "cashless"), c.banks.first().sources.map { it.id })
        assertEquals(listOf("USD", "EUR", "PLN", "GBP"), c.compare.map { it.code })
        assertEquals(listOf(7, 30, 90, 365), c.periods)
        assertEquals("cash", parseMe(sample("me")).favourite)
    }

    @Test fun rates() {
        val nbu = parseRates(sample("rates_nbu"))
        assertTrue(nbu.rates.all { it.single })
        assertNotNull(nbu.nextDate)
        assertEquals(2, nbu.next.size)
        val cash = parseRates(sample("rates_cash"))
        assertTrue(cash.rates.none { it.single } && cash.rates.all { it.buy < it.sale && it.base == "UAH" })
        assertNull(cash.nextDate)
    }

    @Test fun compare() {
        val c = parseCompare(sample("compare"))
        assertEquals("USD", c.ccy.code)
        val best = c.best!!
        val fresh = c.rows.filter { !it.stale && !it.source.reference && it.sale != null }
        assertEquals(fresh.minOf { it.sale!! }, best.buyRate)
        assertEquals(fresh.maxOf { it.buy!! }, best.sellRate)
        assertTrue(best.buyFrom.all { id -> c.rows.any { it.source.id == id } })
    }

    @Test fun bankWithoutRate() {
        val o = sample("compare").put("best", JSONObject.NULL).put("nbu", JSONObject.NULL)
        o.getJSONArray("rows").getJSONObject(0).put("buy", JSONObject.NULL).put("sale", JSONObject.NULL).put("updated_at", JSONObject.NULL)
        val c = parseCompare(o)
        assertNull(c.best)
        assertNull(c.nbu)
        assertNull(c.rows.first().sale)
        assertNull(c.rows.first().at)
    }

    @Test fun metalsAndCrypto() {
        val m = parseMetals(sample("metals")).items.first()
        assertEquals("XAU", m.code)
        assertTrue(m.gram < m.ounce)
        val c = parseCrypto(sample("crypto")).items.first()
        assertEquals("BTC", c.code)
        assertTrue(c.usd > BigDecimal.ONE)
    }

    @Test fun settings() {
        val s = parseSettings(sample("settings"))
        assertEquals("08:30", s.daily.time)
        assertEquals(23 to 8, s.quiet)
        assertEquals(listOf("bank", "best", "asset", "asset"), s.alerts.map { it.group }.sortedBy { listOf("bank", "best", "asset").indexOf(it) })
        assertEquals(1, s.alerts.count { it.night })
        assertEquals(1, s.alerts.count { !it.once })                // «±5%» срабатывает каждый раз
        assertTrue(s.daily.sources.all { id -> s.daily.sourceOptions.any { it.id == id } })
        assertEquals(listOf("metal", "crypto"), s.assets.map { it.kind })
        assertNull(parseSettings(sample("settings").put("quiet", JSONObject.NULL)).quiet)
    }

    @Test fun plan() {
        val now = BigDecimal("42.5")
        assertEquals(R.string.alert_above to "43.00", alertPlan(BigDecimal("43"), now, percent = false))
        assertEquals(R.string.alert_below to "41.00", alertPlan(BigDecimal("41"), now, percent = false))
        assertNull(alertPlan(BigDecimal("42.50"), now, percent = false))
        assertNull(alertPlan(BigDecimal("43"), null, percent = false))
        assertEquals(R.string.alert_each to "1.5", alertPlan(BigDecimal("1.50"), null, percent = true))
    }

    @Test fun chart() {
        val c = parseChart(sample("chart"))
        assertEquals(7, c.days)
        assertTrue(c.lines.all { l -> l.points.zipWithNext().all { (a, b) -> a.t < b.t } })
        assertTrue(c.lines.all { it.points.first().t >= c.start && it.points.last().t <= c.end })
    }
}
