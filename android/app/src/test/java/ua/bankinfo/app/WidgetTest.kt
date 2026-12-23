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
