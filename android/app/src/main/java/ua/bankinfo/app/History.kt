package ua.bankinfo.app

import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/** Сообщение бота, пришедшее на телефон. [src] и [ccy]: о каком курсе речь (для сигналов), иначе пусто. */
data class Note(
    val id: Long, val kind: String, val title: String, val body: String, val ts: Long,
    val src: String = "", val ccy: String = "",
) {
    val text: String get() = listOf(title, body).filter { it.isNotBlank() }.joinToString("\n")
}

/**
 * История уведомлений: последние [MAX] сообщений, только на телефоне. В неё попадают и те, что не показаны
 * в шторке (вид выключен, нет разрешения). При выходе из аккаунта стирается.
 */
class History(private val file: File) {
    fun list(): List<Note> = synchronized(LOCK) { read() }

    /** Повтор того же сообщения (Firebase может доставить его дважды) не добавляется. */
    fun add(n: Note) = synchronized(LOCK) {
        val all = read()
        if (all.any { it.id == n.id }) return@synchronized
        write((all + n).sortedByDescending { it.id }.take(MAX))
    }

    fun clear() = synchronized(LOCK) { file.delete(); Unit }

    private fun read(): List<Note> = runCatching {
        val a = JSONArray(file.readText())
        (0 until a.length()).map { a.getJSONObject(it) }.map { o ->
            Note(o.getLong("id"), o.getString("kind"), o.getString("title"), o.getString("body"), o.getLong("ts"),
                o.optString("src"), o.optString("ccy"))
        }
    }.getOrDefault(emptyList())     // ещё ничего не приходило или файл повреждён

    private fun write(notes: List<Note>) {
        val a = JSONArray()
        notes.forEach {
            a.put(JSONObject().put("id", it.id).put("kind", it.kind).put("title", it.title).put("body", it.body)
                .put("ts", it.ts).put("src", it.src).put("ccy", it.ccy))
        }
        val tmp = File(file.path + ".tmp")      // через переименование: оборвётся запись, прежняя история цела
        tmp.writeText(a.toString())
        tmp.renameTo(file)
    }

    companion object {
        const val MAX = 300
        private val LOCK = Any()
        fun of(filesDir: File) = History(File(filesDir, "history.json"))
    }
}

enum class Screen { Rates, Compare, History }

/** Куда ведёт уведомление: экран и что на нём выбрать (Prefs.choice). */
data class Place(val screen: Screen, val choices: Map<String, String> = emptyMap())

fun placeOf(n: Note): Place = when (n.src) {
    "" -> Place(Screen.History)
    "best_cash", "best_card" -> Place(Screen.Compare, mapOf("compare_ccy" to n.ccy, "compare_kind" to n.src.removePrefix("best_")))
    "metal" -> Place(Screen.Rates, mapOf("rates" to METALS))
    "crypto" -> Place(Screen.Rates, mapOf("rates" to CRYPTO))
    else -> Place(Screen.Rates, mapOf("rates" to n.src))
}
