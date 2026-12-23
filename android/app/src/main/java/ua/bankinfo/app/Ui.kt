package ua.bankinfo.app

import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/** Строка кнопок выбора с прокруткой вбок; выбранная при открытии экрана видна. */
@Composable
fun <T> Chips(items: List<Pair<T, String>>, selected: T, inset: Dp = 12.dp, onSelect: (T) -> Unit) {
    val view = remember { BringIntoViewRequester() }
    LaunchedEffect(Unit) {
        withFrameNanos { }
        view.bringIntoView()
    }
    Row(
        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = inset),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        items.forEach { (id, title) ->
            FilterChip(
                selected = id == selected, onClick = { onSelect(id) }, label = { Text(title) },
                modifier = if (id == selected) Modifier.bringIntoViewRequester(view) else Modifier,
            )
        }
    }
}

/** Карточка с необязательным заголовком. */
@Composable
fun Block(title: String? = null, accent: Boolean = false, content: @Composable () -> Unit) {
    Card(
        Modifier.fillMaxWidth(),
        colors = if (accent) CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.secondaryContainer)
        else CardDefaults.cardColors(),
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            title?.let { Text(it, style = MaterialTheme.typography.titleMedium) }
            content()
        }
    }
}

/** Мелкий пояснительный текст; цвет от карточки, чтобы читался и на цветной. */
@Composable
fun Hint(text: String, modifier: Modifier = Modifier, align: TextAlign? = null) = Text(
    text, modifier, style = MaterialTheme.typography.bodySmall, color = LocalContentColor.current.copy(alpha = 0.75f), textAlign = align,
)

/** «Данные на 14:20» или предупреждение, что источник не отвечает. */
@Composable
fun DataTime(at: String?, stale: Boolean) {
    val t = timeText(at) ?: return
    if (stale) Text(
        stringResource(R.string.data_stale, t), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error,
    ) else Hint(stringResource(R.string.data_at, t))
}

/** Цифры одной ширины: колонки курсов стоят ровно. */
@Composable
fun digits(style: TextStyle = MaterialTheme.typography.bodyLarge): TextStyle = style.copy(fontFeatureSettings = "tnum")
