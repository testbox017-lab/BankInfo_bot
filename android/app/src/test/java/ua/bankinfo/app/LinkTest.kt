package ua.bankinfo.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Ссылка подключения из QR (bot/app_link.py). */
class LinkTest {
    private val uri = "bankinfo://link?t=T-_1&f=https%3A%2F%2Fx.tail.ts.net%2Fbank"

    @Test fun codeAndAddress() = assertEquals(LinkInfo("T-_1", "https://x.tail.ts.net/bank"), parseLink(uri))

    @Test fun linkInsideCopiedMessage() = assertEquals("T-_1", parseLink("📱 Отсканируйте\n\n$uri\nещё текст")?.token)

    @Test fun notALink() {
        assertNull(parseLink("https://example.com/?t=1"))
        assertNull(parseLink("bankinfo://link?t=T"))
        assertNull(parseLink("bankinfo://link?f=https%3A%2F%2Fa"))
        assertNull(parseLink("bankinfo://link?t=%ZZ&f=https%3A%2F%2Fa"))
        assertNull(parseLink("alertsvitlo://link?t=T&f=https%3A%2F%2Fa"))     // QR другого бота
    }

    @Test fun onlyHttps() {
        assertTrue(goodUrl("https://x.ts.net/bank"))
        assertFalse(goodUrl("http://x.ts.net/bank"))
        assertFalse(goodUrl("https://x.ts.net:80811"))
        assertFalse(goodUrl("https://my server"))
    }
}
