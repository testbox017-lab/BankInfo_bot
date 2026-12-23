package ua.bankinfo.app

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

/**
 * Настройки на экране: загрузка из бота и изменения. После изменения показываем ответ бота, а не то, что нажали:
 * на экране всегда то, что действительно сохранено. Изменения идут по одному (busy).
 */
class SettingsEdit(private val api: Api, private val scope: CoroutineScope) {
    var load by mutableStateOf(Load<Settings>())
    private var saved by mutableStateOf<Settings?>(null)
    private var failed by mutableStateOf<Throwable?>(null)
    var busy by mutableStateOf(false)
        private set

    val data: Settings? get() = saved ?: load.data

    fun loaded() { saved = null }

    @Composable
    fun error(): String? = failed?.let { errText(LocalContext.current, it) }
    fun forgetError() { failed = null }

    fun change(onDone: () -> Unit = {}, block: suspend (Api) -> Settings) {
        if (busy) return
        busy = true
        failed = null
        scope.launch {
            try {
                saved = block(api)
                onDone()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                failed = e
            } finally {
                busy = false
            }
        }
    }

    fun save(name: String, value: Any?) = change { it.saveSettings(JSONObject().put(name, value ?: JSONObject.NULL)) }
}

@Composable
fun rememberSettings(api: Api): SettingsEdit {
    val scope = rememberCoroutineScope()
    val edit = remember { SettingsEdit(api, scope) }
    val s = rememberLoad(api, "settings") { it.settings() }
    LaunchedEffect(s.data) { edit.loaded() }        // перечитали из бота: там могло что-то поменяться в чате
    edit.load = s
    return edit
}

@Composable
fun ErrorText(text: String) =
    Text("⚠️ $text", color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)

@Composable
fun SwitchRow(text: String, on: Boolean, enabled: Boolean = true, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp), Alignment.CenterVertically) {
        Text(text, Modifier.weight(1f))
        Switch(checked = on, onCheckedChange = onChange, enabled = enabled)
    }
}

/** Несколько вариантов сразу; последний выключить нельзя: пустую сводку бот не делает. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun MultiChoice(title: String, options: List<Option>, chosen: List<String>, enabled: Boolean, onChange: (List<String>) -> Unit) {
    var last by remember { mutableStateOf(false) }
    Text(title, style = MaterialTheme.typography.titleSmall)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        options.forEach { o ->
            val on = o.id in chosen
            FilterChip(selected = on, enabled = enabled, label = { Text((if (on) "✓ " else "") + o.title) }, onClick = {
                last = on && chosen.size == 1
                if (!last) onChange(if (on) chosen - o.id else chosen + o.id)
            })
        }
    }
    if (last) ErrorText(stringResource(R.string.daily_last))
}

private const val DEFAULT_TIME = "09:00"

/** «☀️ Ежедневная сводка»: те же настройки, что в боте. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun DigestSection(d: Daily, edit: SettingsEdit) = Block(stringResource(R.string.daily_title)) {
    var ask by remember { mutableStateOf(false) }
    SwitchRow(stringResource(R.string.daily_on), d.time != null, !edit.busy) { edit.save("daily_time", if (it) DEFAULT_TIME else null) }
    if (d.time == null) return@Block
    OutlinedButton(onClick = { ask = true }, enabled = !edit.busy) { Text(stringResource(R.string.daily_time, d.time)) }
    SwitchRow(stringResource(R.string.daily_weekdays), d.weekdays, !edit.busy) { edit.save("weekdays", it) }
    MultiChoice(stringResource(R.string.daily_what), d.sourceOptions, d.sources, !edit.busy) {
        edit.save("digest_sources", JSONArray(it))
    }
    MultiChoice(stringResource(R.string.daily_ccys), d.ccyOptions.map { Option(it, it) }, d.ccys, !edit.busy) {
        edit.save("digest_ccys", JSONArray(it))
    }
    if (ask) {
        val state = rememberTimePickerState(d.time.substringBefore(':').toInt(), d.time.substringAfter(':').toInt(), is24Hour = true)
        AlertDialog(
            onDismissRequest = { ask = false },
            text = { TimePicker(state) },
            confirmButton = {
                TextButton(onClick = {
                    ask = false
                    edit.save("daily_time", hour(state.hour).dropLast(2) + state.minute.toString().padStart(2, '0'))
                }) { Text(stringResource(R.string.save)) }
            },
            dismissButton = { TextButton(onClick = { ask = false }) { Text(stringResource(R.string.cancel)) } },
        )
    }
}

fun hour(h: Int): String = h.toString().padStart(2, '0') + ":00"

/** «🌙 Тихие часы»: любой час начала и конца (в боте только готовые варианты). */
@Composable
fun QuietSection(q: Pair<Int, Int>?, edit: SettingsEdit) = Block(stringResource(R.string.quiet_title)) {
    fun save(from: Int, to: Int) = edit.save("quiet", JSONArray(listOf(from, to)))
    SwitchRow(stringResource(R.string.quiet_on), q != null, !edit.busy) { if (it) save(23, 8) else edit.save("quiet", null) }
    if (q != null) Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        HourButton(R.string.quiet_from, q.first, skip = q.second, !edit.busy) { save(it, q.second) }
        HourButton(R.string.quiet_to, q.second, skip = q.first, !edit.busy) { save(q.first, it) }
    }
    Hint(stringResource(R.string.quiet_hint))
}

@Composable
private fun HourButton(label: Int, value: Int, skip: Int, enabled: Boolean, onPick: (Int) -> Unit) = Box {
    var open by remember { mutableStateOf(false) }
    OutlinedButton(onClick = { open = true }, enabled = enabled) { Text(stringResource(label, hour(value))) }
    DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
        (0..23).filter { it != skip }.forEach { h ->
            DropdownMenuItem(text = { Text((if (h == value) "✓ " else "") + hour(h)) }, onClick = { open = false; onPick(h) })
        }
    }
}
