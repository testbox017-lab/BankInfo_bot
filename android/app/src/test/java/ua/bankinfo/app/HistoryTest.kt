package ua.bankinfo.app

import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File

class HistoryTest {
    @get:Rule
    val tmp = TemporaryFolder()

    private fun note(id: Long, kind: String = Push.RATE, src: String = "", ccy: String = "") = Note(id, kind, "USD «нал»", "42.50\nещё", id, src, ccy)

    @Test
    fun keepsNewestFirstAndSurvivesRestart() {
        listOf(2L, 3L, 1L, 3L).forEach { History.of(tmp.root).add(note(it, src = "cash", ccy = "USD")) }
        val saved = History.of(tmp.root).list()
        assertEquals(listOf(3L, 2L, 1L), saved.map { it.id })     // повтор не добавился, опоздавшее на своём месте
        assertEquals(note(3, src = "cash", ccy = "USD"), saved.first())
    }

    @Test
    fun forgetsOldestOverLimit() {
        val h = History.of(tmp.root)
        (1L..History.MAX + 5).forEach { h.add(note(it)) }
        assertEquals(History.MAX, h.list().size)
        assertEquals(6L, h.list().last().id)
    }

    @Test
    fun damagedFileIsEmptyHistory() {
        File(tmp.root, "history.json").writeText("[{")
        val h = History.of(tmp.root)
        assertEquals(emptyList<Note>(), h.list())
        h.add(note(1))
        assertEquals(1, h.list().size)
        h.clear()
        assertEquals(emptyList<Note>(), h.list())
    }

    @Test
    fun notificationOpensItsRate() {
        assertEquals(Place(Screen.Rates, mapOf("rates" to "mono")), placeOf(note(1, src = "mono", ccy = "USD")))
        assertEquals(Place(Screen.Rates, mapOf("rates" to METALS)), placeOf(note(1, src = "metal", ccy = "XAU")))
        assertEquals(
            Place(Screen.Compare, mapOf("compare_ccy" to "EUR", "compare_kind" to "card")), placeOf(note(1, src = "best_card", ccy = "EUR")),
        )
        assertEquals(Place(Screen.History), placeOf(note(1, Push.DIGEST)))
    }
}
