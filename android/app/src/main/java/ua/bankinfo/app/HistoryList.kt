package ua.bankinfo.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import java.time.Instant

private const val ALL = "all"
private const val SHORT = 4     // строк текста, пока сообщение не раскрыли

/** История уведомлений: новые сверху, фильтр по видам. Хранится на телефоне, связь не нужна. */
@Composable
fun HistoryList(onOpen: (Note) -> Unit) {
    val ctx = LocalContext.current
    val history = remember { History.of(ctx.filesDir) }
    val arrived by Push.arrived.collectAsState()
    var cleared by remember { mutableIntStateOf(0) }
    var kind by rememberSaveable { mutableStateOf(ALL) }
    var ask by remember { mutableStateOf(false) }
    val all = remember(arrived, cleared) { history.list() }
    val shown = all.filter { kind == ALL || it.kind == kind }

    Column(Modifier.fillMaxSize()) {
        Chips(
            listOf(ALL to stringResource(R.string.history_all)) + Push.kinds.map { it.id to "${it.icon} ${stringResource(it.title)}" }, kind,
        ) { kind = it }
        LazyColumn(
            Modifier.fillMaxSize(), contentPadding = PaddingValues(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (shown.isEmpty()) item { Text(stringResource(if (all.isEmpty()) R.string.history_empty else R.string.history_none)) }
            items(shown, key = { it.id }) { NoteCard(it, onOpen) }
            if (all.isNotEmpty()) item {
                TextButton(onClick = { ask = true }) { Text(stringResource(R.string.history_clear)) }
            }
        }
    }
    if (ask) AlertDialog(
        onDismissRequest = { ask = false },
        text = { Text(stringResource(R.string.history_clear_ask)) },
        confirmButton = {
            TextButton(onClick = { ask = false; history.clear(); cleared++ }) { Text(stringResource(R.string.yes)) }
        },
        dismissButton = { TextButton(onClick = { ask = false }) { Text(stringResource(R.string.cancel)) } },
    )
}

/** Нажатие раскрывает длинный текст; у сигнала есть ещё переход к этому курсу. */
@Composable
private fun NoteCard(n: Note, onOpen: (Note) -> Unit) {
    var open by rememberSaveable(n.id) { mutableStateOf(false) }
    var cut by remember { mutableStateOf(false) }
    Card(Modifier.fillMaxWidth().clickable(enabled = cut || open) { open = !open }) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(n.title, style = MaterialTheme.typography.titleSmall)
            if (n.body.isNotBlank()) Text(
                n.body, maxLines = if (open) Int.MAX_VALUE else SHORT, overflow = TextOverflow.Ellipsis,
                onTextLayout = { if (!open) cut = it.hasVisualOverflow },
            )
            Row(Modifier.fillMaxWidth(), Arrangement.SpaceBetween, Alignment.CenterVertically) {
                Hint(timeText(Instant.ofEpochMilli(n.ts)) + if (cut && !open) " · " + stringResource(R.string.history_more) else "")
                if (n.src.isNotBlank()) TextButton(onClick = { onOpen(n) }) { Text(stringResource(R.string.history_open)) }
            }
        }
    }
}
