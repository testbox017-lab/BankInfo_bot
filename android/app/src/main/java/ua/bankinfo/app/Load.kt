package ua.bankinfo.app

import android.content.Context
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import kotlinx.coroutines.CancellationException
import org.json.JSONException
import java.time.Instant

/** Данные экрана: последние удачные (data), ошибка последней загрузки и время данных. */
data class Load<T>(
    val data: T? = null, val error: Throwable? = null, val at: Long = 0, val tried: Long = 0,
    val busy: Boolean = true, val refresh: () -> Unit = {},
)

private const val STALE_MS = 60_000L

/**
 * Загружает данные при открытии экрана, жестом вниз и при возврате в приложение, если им больше минуты.
 * Пока грузится новое или связи нет, остаётся старое, а на только что открытом экране последний ответ бота,
 * сохранённый на телефоне.
 */
@Composable
fun <T : Any> rememberLoad(api: Api, key: Any, load: suspend (Api) -> T): Load<T> {
    var state by remember(key) { mutableStateOf(Load<T>()) }
    var again by remember(key) { mutableIntStateOf(0) }
    LifecycleResumeEffect(key) {
        if (state.tried > 0 && System.currentTimeMillis() - state.tried > STALE_MS) again++
        onPauseOrDispose { }
    }
    LaunchedEffect(key, again) {
        state = state.copy(busy = true)
        if (state.data == null) {
            val phone = api.saved()
            try {
                state = state.copy(data = load(phone), at = phone.savedAt)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {        // ещё не сохраняли или формат уже другой: ждём бота
            }
        }
        state = try {
            val d = load(api)
            val now = System.currentTimeMillis()
            state.copy(data = d, error = null, at = now, tried = now, busy = false)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            state.copy(error = e, tried = System.currentTimeMillis(), busy = false)
        }
    }
    return state.copy(refresh = { again++ })
}

/** Обновить не вышло: почему и какого времени данные на экране. */
@Composable
fun LoadError(s: Load<*>, modifier: Modifier = Modifier) {
    val e = s.error ?: return
    val ctx = LocalContext.current
    val old = if (s.data == null) "" else "\n" + stringResource(R.string.updated_at, timeText(Instant.ofEpochMilli(s.at)))
    Text("⚠️ " + errText(ctx, e) + old, modifier, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
}

/** Экран с загрузкой: жест вниз обновляет, содержимое прокручивается. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun <T : Any> Loader(s: Load<T>, content: @Composable (T) -> Unit) {
    PullToRefreshBox(isRefreshing = s.busy, onRefresh = s.refresh, modifier = Modifier.fillMaxSize()) {
        Page {
            LoadError(s)
            val d = s.data
            if (d != null) content(d) else if (s.busy) Text(stringResource(R.string.loading))
            // прокрутка и высота нужны, чтобы жест работал и на пустом экране
            if (d == null) Box(Modifier.fillMaxWidth().padding(top = 400.dp))
        }
    }
}

@Composable
fun Page(content: @Composable () -> Unit) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) { content() }
}

fun errText(ctx: Context, e: Throwable): String = when (e) {
    is ApiError.Network -> ctx.getString(R.string.err_network)
    is ApiError.BadToken -> ctx.getString(R.string.err_token)
    is ApiError.BadUrl -> ctx.getString(R.string.err_url)
    is ApiError.Source -> ctx.getString(R.string.err_source)
    is ApiError.Rejected -> ctx.getString(
        when (e.error) {
            "already_reached" -> R.string.err_reached
            "bad_threshold" -> R.string.err_threshold
            else -> R.string.err_rejected
        }
    )
    is ApiError.Busy -> ctx.getString(R.string.err_busy)
    is ApiError.Server -> ctx.getString(R.string.err_server, e.code)
    is JSONException, is NumberFormatException -> ctx.getString(R.string.err_data)
    else -> e.message ?: e.javaClass.simpleName
}
