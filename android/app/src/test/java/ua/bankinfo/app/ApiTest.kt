package ua.bankinfo.app

import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeoutOrNull
import mockwebserver3.MockResponse
import mockwebserver3.MockWebServer
import mockwebserver3.SocketEffect
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import java.nio.file.Files
import java.util.concurrent.TimeUnit
import kotlin.system.measureTimeMillis

/** Сеть приложения: отмена, обрыв, повторы и разбор ответов на настоящем OkHttp. */
class ApiTest {
    private val server = MockWebServer()
    private var rejected = 0
    private val me = """{"api":1,"version":"abc","device":"POCO","lang":"ru","favourite":"mono"}"""

    @Before fun start() = server.start()
    @After fun stop() = server.close()

    // адрес с путём, как у бота за Funnel: https://…ts.net/bank
    private fun api(offline: Offline? = null) =
        Api(server.url("/bank").toString(), "TOK", "ru", offline) { rejected++ }
    private fun answer(code: Int, body: String) = server.enqueue(MockResponse(code = code, body = body))
    private fun drop() = server.enqueue(MockResponse.Builder().onResponseStart(SocketEffect.CloseSocket()).build())
    private fun errorOf(block: suspend () -> Unit): Throwable? = runBlocking { runCatching { block() }.exceptionOrNull() }

    @Test fun sendsTokenPathAndLanguage() = runBlocking {
        answer(200, me)
        assertEquals(Me("POCO", "abc", "mono"), api().me())
        val r = server.takeRequest()
        assertEquals("Bearer TOK", r.headers["Authorization"])
        assertEquals("/bank/api/v1/me", r.url.encodedPath)
        answer(200, """{"metals":[],"updated_at":null,"stale":false}""")
        assertEquals(Metals(null, false, emptyList()), api().metals())
        assertEquals("ru", server.takeRequest().url.queryParameter("lang"))
    }

    @Test fun timeoutCancelsAtOnce() {
        server.enqueue(MockResponse.Builder().code(200).body("{}").headersDelay(5, TimeUnit.SECONDS).build())
        val ms = measureTimeMillis { assertNull(runBlocking { withTimeoutOrNull(300) { api().me() } }) }
        assertTrue("ждали $ms мс", ms < 3000)
    }

    @Test fun brokenPostIsNotRepeated() {
        drop()
        answer(200, "{}")
        assertTrue(errorOf { api().logout() } is ApiError.Network)
        assertEquals(1, server.requestCount)
    }

    @Test fun linkIsRepeatedOnce() = runBlocking {
        drop()
        answer(200, """{"token":"NEW"}""")
        assertEquals("NEW", api().link())
        assertEquals(2, server.requestCount)
    }

    @Test fun pushAddressAndCheck() = runBlocking {
        answer(200, """{"push":true}""")
        assertTrue(api().setFcm("ADDRESS"))
        assertEquals("""{"token":"ADDRESS"}""", server.takeRequest().body!!.utf8())
        answer(200, """{"push":false}""")
        assertEquals(false, api().setFcm(null))
        assertEquals("""{"token":null}""", server.takeRequest().body!!.utf8())
        answer(200, """{"ok":true}""")
        answer(409, """{"error":"no_push"}""")
        answer(429, """{"error":"too_many_requests"}""")
        drop()
        assertEquals(listOf(200, 409, 429, 0), List(4) { api().pushTest("id", 0) })
    }

    @Test fun onlyBotCanRejectToken() {
        answer(401, "<html>Увійдіть у Wi-Fi</html>")
        assertTrue(errorOf { api().me() } is ApiError.Server)
        assertEquals(0, rejected)
        answer(401, """{"error":"unauthorized"}""")
        assertTrue(errorOf { api().me() } is ApiError.BadToken)
        assertEquals(1, rejected)
    }

    @Test fun lastAnswersStayOnPhone() {
        val files = Files.createTempDirectory("offline").toFile()
        val offline = Offline(Offline.dir(files), "TOK")
        assertTrue(errorOf { api(offline).saved().me() } is NotSaved)
        answer(200, me)
        runBlocking { api(offline).me() }
        answer(503, """{"error":"source_unavailable"}""")   // сбой: на телефоне прежний ответ
        assertTrue(errorOf { api(offline).me() } is ApiError.Source)
        answer(200, "<html>портал</html>")                  // и чужая страница его не портит
        assertTrue(errorOf { api(offline).me() } is ApiError.Network)
        val asked = server.requestCount
        val phone = api(offline).saved()
        assertEquals("POCO", runBlocking { phone.me() }.device)
        assertTrue(System.currentTimeMillis() - phone.savedAt < 60_000)
        assertTrue(errorOf { phone.logout() } is NotSaved)
        assertEquals(asked, server.requestCount)            // без сети
        files.deleteRecursively()
    }

    @Test fun changedSettingsStayOnPhone() = runBlocking {
        val files = Files.createTempDirectory("offline").toFile()
        val offline = Offline(Offline.dir(files), "TOK")
        answer(200, javaClass.getResource("/api/settings.json")!!.readText())
        api(offline).addAlert(AlertTarget("cash", "USD", "buy"), "1.5%")
        val r = server.takeRequest()
        assertEquals("/bank/api/v1/alerts", r.url.encodedPath)
        val body = JSONObject(r.body!!.utf8())
        assertEquals(listOf("cash", "USD", "buy", "1.5%"), listOf("kind", "ccy", "side", "threshold").map(body::getString))
        assertEquals("08:30", api(offline).saved().settings().daily.time)
        answer(400, """{"error":"already_reached"}""")
        val e = errorOf { api(offline).saveSettings(JSONObject()) }
        assertEquals("already_reached", (e as ApiError.Rejected).error)
        files.deleteRecursively()
        Unit
    }

    @Test fun otherAnswers() {
        answer(429, """{"error":"too_many_requests"}""")
        assertTrue(errorOf { api().me() } is ApiError.Busy)
        answer(502, "")
        assertTrue(errorOf { api().me() } is ApiError.Server)
        assertTrue(errorOf { Api("https://100.1.2.3:99999", "T").me() } is ApiError.BadUrl)
        assertEquals(0, rejected)
    }
}
