package ua.bankinfo.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.math.BigDecimal
import java.time.Instant
import java.time.LocalDate

class FormatTest {
    private fun d(s: String) = BigDecimal(s)
    private fun String.plain() = replace('\u00A0', ' ')

    @Test fun numbersLikeInBot() {
        assertEquals("41.45", rateText(d("41.4501")))
        assertEquals("0.2875", rateText(d("0.28751")))
        assertEquals("1 234 567.50", money(d("1234567.5")).plain())
        assertEquals("-1 000", money(d("-1000"), 0).plain())
        assertEquals("0.00001234", coinText(d("0.000012341")))
        assertEquals("98 000.00", coinText(d("98000")).plain())
    }

    @Test fun changes() {
        assertEquals("▲0.15", changeText(d("0.15")))
        assertEquals("▼0.0021", changeText(d("-0.0021")))
        assertEquals("▼1.20%", changeText(d("-1.2"), "%"))
        assertNull(changeText(d("0.00")))
        assertNull(changeText(null))
    }

    @Test fun kyivTime() {
        val at = Instant.parse("2026-12-22T22:30:00Z")
        assertEquals("00:30", timeText(at, LocalDate.of(2026, 12, 23)))
        assertEquals("23.12 00:30", timeText(at, LocalDate.of(2026, 12, 24)))
        assertEquals("23.12.2026", dateText("2026-12-23"))
        assertEquals("23.12.2026", dateText("2026-12-23T10:00:00+02:00"))
        assertEquals("??", dateText("??"))
    }

    @Test fun amounts() {
        assertEquals(d("1000.50"), parseAmount(" 1 000,50 "))
        listOf("", "0", "-5", "1.2.3", "abc", "1e9", "1234567890123", ".").forEach { assertNull(it, parseAmount(it)) }
    }

    @Test fun conversion() {
        val c = convert(d("100"), d("41"), d("42"), inUah = false)!!
        assertEquals(0, d("4100").compareTo(c.sell))        // продаю 100 USD: банк покупает по 41
        assertEquals(0, d("4200").compareTo(c.buy))         // покупаю 100 USD: банк продаёт по 42
        val u = convert(d("4200"), d("40"), d("42"), inUah = true)!!
        assertEquals(0, d("105").compareTo(u.sell))
        assertEquals(0, d("100").compareTo(u.buy))
        assertNull(convert(d("1"), d("0"), d("42"), inUah = true))
    }

    @Test fun axis() {
        listOf(41.0 to 42.0, 41.37 to 41.41, 0.2801 to 0.2899, 12000.0 to 98000.0, 41.4 to 41.44).forEach { (lo, hi) ->
            val t = ticks(lo, hi)
            assertTrue("$lo..$hi: $t", t.size in 2..6 && t.all { it >= lo - 1e-9 && it <= hi + 1e-9 })
        }
        assertEquals(listOf(5.0), ticks(5.0, 5.0))
    }

    @Test fun valueHoldsUntilNextPoint() {
        val l = Line("x", listOf(Point(100, 1.0), Point(200, 2.0)))
        assertNull(l.at(99))
        assertEquals(1.0, l.at(100)!!, 0.0)
        assertEquals(1.0, l.at(199)!!, 0.0)
        assertEquals(2.0, l.at(500)!!, 0.0)
    }
}
