package ua.bankinfo.app

import android.app.Activity
import android.app.LocaleManager
import android.appwidget.AppWidgetManager
import android.content.Intent
import android.os.LocaleList
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.lifecycle.compose.LifecycleResumeEffect
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

/**
 * «⚙️ Ещё». Порядок разделов единый для приложений всех ботов (образец: «Монитор»): разделы бота (сводка, тихие
 * часы), подключение, push, отпечаток, виджет, язык, обновление приложения, выход. Язык, обновление и выход работают и без связи.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MoreTab(api: Api, prefs: Prefs, onExit: () -> Unit) {
    var askLang by remember { mutableStateOf(false) }
    val s = rememberLoad(api, "me") { it.me() }
    val edit = rememberSettings(api)
    PullToRefreshBox(isRefreshing = s.busy, onRefresh = { s.refresh(); edit.load.refresh() }, modifier = Modifier.fillMaxSize()) {
        Page {
            if (s.error == null) LoadError(edit.load)      // нет связи: об этом уже сказано в подключении
            edit.error()?.let { ErrorText(it) }
            edit.data?.let {
                DigestSection(it.daily, edit)
                QuietSection(it.quiet, edit)
            }
            Block(stringResource(R.string.conn_title)) {
                LoadError(s)
                Text(stringResource(R.string.conn_url, prefs.url))
                s.data?.let {
                    Text(stringResource(R.string.conn_device, it.device))
                    Text(stringResource(R.string.conn_bot, it.version))
                }
                if (s.error != null) OutlinedButton(onClick = s.refresh) { Text(stringResource(R.string.conn_retry)) }
                else if (s.tried > 0 && !s.busy) Text(stringResource(R.string.conn_ok))
            }
            Block { PushSection(api, prefs, s.data) }
            LockSwitch(prefs)
            Widgets()
            OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { askLang = true }) {
                Text(stringResource(R.string.lang_button))
            }
            UpdateCard(ready = !s.busy && !edit.load.busy)
            Button(modifier = Modifier.fillMaxWidth(), onClick = onExit) { Text(stringResource(R.string.exit)) }
        }
    }
    if (askLang) LanguageDialog { askLang = false }
}

/** «🔒 Вход по отпечатку»: и включить, и выключить можно только после подтверждения. */
@Composable
private fun LockSwitch(prefs: Prefs) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    var on by remember { mutableStateOf(prefs.lock) }
    var missing by remember { mutableStateOf(false) }
    val title = stringResource(R.string.lock_title)
    val prompt = stringResource(R.string.lock_confirm)
    Block {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(title, Modifier.weight(1f))
            Switch(checked = on, modifier = Modifier.semantics { contentDescription = title }, onCheckedChange = { want ->
                // выключить можно и без подтверждения, если блокировки экрана на телефоне больше нет
                val can = Auth.available(ctx)
                missing = want && !can
                if (!missing) scope.launch {
                    if (!can || Auth.confirm(ctx, title, prompt)) {
                        on = want
                        prefs.lock = want
                        Lock.open.value = true
                        (ctx as? Activity)?.setRecentsScreenshotEnabled(!want)
                    }
                }
            })
        }
        Hint(stringResource(R.string.lock_hint))
        if (missing) ErrorText(stringResource(R.string.lock_missing))
    }
}

/** Виджеты, которые уже стоят на главном экране (нажатие открывает настройку), и кнопка «добавить». */
@Composable
private fun Widgets() {
    val ctx = LocalContext.current
    var ids by remember { mutableStateOf(emptyList<Int>()) }
    LifecycleResumeEffect(Unit) {
        ids = Widget.ids(ctx).toList()
        onPauseOrDispose { }
    }
    Block(stringResource(R.string.widget_title)) {
        ids.forEach { id ->
            val codes = Widget.codes(ctx, id).joinToString(", ").ifEmpty { stringResource(R.string.widget_auto) }
            OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = {
                ctx.startActivity(Intent(ctx, WidgetActivity::class.java).putExtra(AppWidgetManager.EXTRA_APPWIDGET_ID, id))
            }) { Text("⚙️ " + Widget.title(ctx, id).ifEmpty { stringResource(R.string.app_name) } + " · " + codes) }
        }
        OutlinedButton(modifier = Modifier.fillMaxWidth(), onClick = { Widget.pin(ctx) }) { Text(stringResource(R.string.widget_add)) }
        Hint(stringResource(R.string.widget_hint))
    }
}

/** «🔔 Push-уведомления»: выбор действует на телефоне сразу, бот узнаёт о нём при первой связи. */
@Composable
private fun PushSection(api: Api, prefs: Prefs, me: Me?) {
    val ctx = LocalContext.current
    PushCard(
        unavailable = if (Push.built) null else stringResource(R.string.push_off_build),
        trouble = if (me != null && me.push != true) stringResource(R.string.push_off_server) else null,
        wanted = prefs.pushOn,
        onWanted = { prefs.pushOn = it },
        kinds = Push.kinds.map { PushKind(it.id, "${it.icon} ${stringResource(it.title)}", alarm = it.id == Push.RATE) },
        off = prefs.kindsOff,
        onOff = { prefs.kindsOff = it },
        sync = {
            try {
                if (Push.sync(ctx)) null else ctx.getString(R.string.push_off_server)
            } catch (e: CancellationException) {
                throw e
            } catch (_: ApiError.Network) {
                ctx.getString(R.string.push_no_link)
            } catch (e: ApiError) {
                if (e is ApiError.Server && e.code == 404) ctx.getString(R.string.push_off_server) else errText(ctx, e)
            } catch (e: Exception) {        // Firebase не выдал адрес: нет сервисов Google или связи с ними
                ctx.getString(R.string.push_no_google, rootCause(e))
            }
        },
        probe = api::pushTest,
    )
}

/** «🚪 Выход»: закрыть приложение или отключить телефон от бота. */
@Composable
fun ExitDialog(onClose: () -> Unit, onLogout: () -> Unit) {
    val activity = LocalActivity.current
    var sure by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(stringResource(if (sure) R.string.logout_title else R.string.exit_title)) },
        text = { Text(stringResource(if (sure) R.string.logout_text else R.string.exit_text)) },
        confirmButton = {
            if (sure) TextButton(onClick = onLogout) { Text(stringResource(R.string.logout_yes)) }
            else TextButton(onClick = { onClose(); activity?.finishAndRemoveTask() }) { Text(stringResource(R.string.exit_close)) }
        },
        dismissButton = {
            if (sure) TextButton(onClick = onClose) { Text(stringResource(R.string.cancel)) }
            else TextButton(onClick = { sure = true }) { Text(stringResource(R.string.exit_logout)) }
        },
    )
}

/** Язык приложения (Android 13+, LocaleManager): «как в системе», украинский или русский.
 *  Android сам перезапускает экран с новым языком и показывает выбор в настройках приложения. */
@Composable
fun LanguageDialog(onDone: () -> Unit) {
    val lm = LocalContext.current.getSystemService(LocaleManager::class.java)
    val now = lm.applicationLocales.toLanguageTags()
    fun pick(tag: String) {
        lm.applicationLocales = if (tag.isEmpty()) LocaleList.getEmptyLocaleList() else LocaleList.forLanguageTags(tag)
        onDone()
    }
    AlertDialog(
        onDismissRequest = onDone,
        title = { Text(stringResource(R.string.lang_title)) },
        text = {
            Column {
                listOf("" to R.string.lang_system, "uk" to R.string.lang_uk, "ru" to R.string.lang_ru).forEach { (tag, name) ->
                    TextButton(modifier = Modifier.fillMaxWidth(), onClick = { pick(tag) }) {
                        Text((if (now == tag) "✓ " else "") + stringResource(name))
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDone) { Text(stringResource(R.string.cancel)) } },
    )
}
