package ua.bankinfo.app

import android.os.SystemClock
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import kotlinx.coroutines.launch

/**
 * Вход по отпечатку, если его включили в «Ещё». Закрыто после запуска и когда приложения не было на экране
 * дольше минуты: выбрать фото QR или ответить на звонок можно без повторного отпечатка.
 */
object Lock {
    private const val GRACE_MS = 60_000L
    val open = mutableStateOf(false)
    private var left = 0L

    fun hidden(now: Long = SystemClock.elapsedRealtime()) { left = now }

    fun shown(now: Long = SystemClock.elapsedRealtime()) {
        if (left != 0L && now - left > GRACE_MS) open.value = false
        left = 0
    }
}

/** Экран вместо приложения: сразу спрашивает отпечаток, кнопка нужна, если его отменили. */
@Composable
fun LockScreen() {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val asking = remember { mutableStateOf(false) }
    val title = stringResource(R.string.app_name)
    val text = stringResource(R.string.lock_prompt)
    fun ask() {
        // блокировку экрана на телефоне убрали: подтвердить нечем, и защищать приложение отдельно незачем
        if (!Auth.available(ctx)) { Lock.open.value = true; return }
        if (asking.value) return
        asking.value = true
        scope.launch {
            try {
                if (Auth.confirm(ctx, title, text)) Lock.open.value = true
            } finally {
                asking.value = false
            }
        }
    }
    val first = remember { mutableStateOf(true) }
    LifecycleResumeEffect(Unit) {
        if (first.value) { first.value = false; ask() }
        onPauseOrDispose { }
    }
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically), horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text("🔒", style = MaterialTheme.typography.displayMedium)
        Text(text, textAlign = TextAlign.Center)
        Button(onClick = ::ask, enabled = !asking.value) { Text(stringResource(R.string.lock_open)) }
    }
}
