package ua.bankinfo.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.math.BigDecimal

class WidgetTest {
    private fun rate(code: String) = Rate(Ccy(code, code, ""), "UAH", BigDecimal.ONE, BigDecimal.TEN, null)
    private fun codes(height: Int, vararg all: String) = widgetRates(all.map(::rate), height).map { it.ccy.code }

    @Test
    fun mainCurrenciesFirstAsManyAsFit() {
        val all = arrayOf("CHF", "GBP", "EUR", "USD", "CZK")
        assertEquals(listOf("USD", "EUR", "GBP"), codes(0, *all))
        assertEquals(listOf("USD"), codes(60, *all))
        assertEquals(listOf("USD", "EUR", "GBP", "CHF"), codes(150, *all))
        assertEquals(5, codes(900, *all).size)
    }

    @Test
    fun chosenCurrenciesOnly() {
        val rates = listOf("CHF", "GBP", "EUR", "USD", "CZK").map(::rate)
        fun shown(height: Int, vararg codes: String) = widgetRates(rates, height, codes.toList()).map { it.ccy.code }
        assertEquals(listOf("USD", "CHF"), shown(900, "CHF", "USD"))
        assertEquals(listOf("USD"), shown(60, "CHF", "USD"))
        // у банка нет ни одной из выбранных: показываем основные, а не пустой виджет
        assertEquals(listOf("USD", "EUR", "GBP"), shown(0, "JPY"))
    }

    @Test
    fun bestWidgetCurrencies() {
        val known = listOf("USD", "EUR", "PLN", "CHF")
        assertEquals(listOf("USD", "EUR", "PLN"), bestCodes(known, emptyList()))
        assertEquals(listOf("CHF"), bestCodes(known, listOf("CHF", "JPY")))
    }

    @Test
    fun ownCurrenciesOnTop() {
        val rates = listOf("USD", "EUR", "CHF").map(::rate)
        fun split(vararg mine: String) = splitMine(rates, mine.toList()).let { (a, b) -> a.map { it.ccy.code } to b.map { it.ccy.code } }
        assertEquals(listOf("USD", "CHF") to listOf("EUR"), split("CHF", "USD"))
        assertEquals(listOf("USD", "EUR", "CHF") to emptyList<String>(), split())
        assertEquals(listOf("USD", "EUR", "CHF") to emptyList<String>(), split("JPY"))
    }

    @Test
    fun thresholdsOnChart() {
        fun alert(kind: String, side: String, target: String?) = AlertItem(1, "", "", true, false, kind, "USD", side, target?.let { BigDecimal(it) })
        val all = listOf(alert("cash", "sale", "43.5"), alert("cash", "buy", "41"), alert("cash", "sale", null), alert("best_cash", "buy", "44"), alert("best_cash", "sale", "42"))
        assertEquals(listOf(BigDecimal("41"), BigDecimal("43.5")), marksOf(all, "cash", "USD"))
        assertEquals(listOf(BigDecimal("42")), marksOf(all, "all_cash", "USD"))
        assertEquals(emptyList<BigDecimal>(), marksOf(all, "cash", "EUR"))
        // близкий порог расширяет график, далёкий нет
        assertEquals(41.0 to 43.5, plotRange(42.0, 43.0, listOf(41.0, 43.5, 60.0)))
    }

    @Test
    fun lockReturnsAfterMinuteAway() {
        Lock.open.value = true
        Lock.hidden(1_000)
        Lock.shown(50_000)
        assertTrue(Lock.open.value)
        Lock.hidden(60_000)
        Lock.shown(130_000)
        assertFalse(Lock.open.value)
    }
}
