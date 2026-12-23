package ua.bankinfo.app

import android.Manifest
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch

class MainActivity : ComponentActivity() {
    /** Ссылка bankinfo://link?…, по которой открыли приложение (нажатие в Telegram). */
    private val linkText = mutableStateOf<String?>(null)

    /** Нажатое уведомление: что открыть и какой текст показать сверху. */
    private val note = mutableStateOf<Note?>(null)

    /** Ссылку и уведомление обрабатываем один раз: из списка недавних приложений Android приносит тот же intent снова. */
    private fun take(intent: Intent) {
        if (intent.flags and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY != 0) return
        intent.data?.takeIf { it.scheme == "bankinfo" && it.host == "link" }?.let { linkText.value = it.toString() }
        noteFrom(intent)?.let { note.value = it }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        take(intent)
    }

    override fun onStart() {
        super.onStart()
        Lock.shown()
        // в списке недавних приложений вместо снимка экрана пусто, если приложение закрыто отпечатком
        setRecentsScreenshotEnabled(!Prefs(this).lock)
    }

    override fun onStop() {
        super.onStop()
        Lock.hidden()
    }

    override fun onResume() {
        super.onResume()
        Widget.poke(this)
    }

    // поворот и смену темы экран переживает без перезапуска (configChanges в манифесте),
    // но цвет значков системных панелей нужно выставить заново
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        enableEdgeToEdge()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) take(intent)
        Push.channels(this)
        val prefs = Prefs(this)
        setContent {
            val ctx = LocalContext.current
            val scheme = if (isSystemInDarkTheme()) dynamicDarkColorScheme(ctx) else dynamicLightColorScheme(ctx)
            MaterialTheme(colorScheme = scheme) {
                Surface(Modifier.fillMaxSize()) {
                    val change by Session.changes.collectAsState()
                    val linked = remember(change) { prefs.linked }
                    val screens = rememberSaveableStateHolder()
                    // без подключения закрывать нечего, а отпечаток посреди сканирования QR только помешал бы
                    if (linked && prefs.lock && !Lock.open.value) LockScreen()
                    else if (linked) {
                        // новое подключение: все экраны с нуля; после отпечатка: то же место, что и до него
                        val token = remember(change) { prefs.token }
                        key(token) {
                            screens.SaveableStateProvider(token.hashCode()) {
                                MainScreen(remember { Session.api(ctx) }, prefs, note) { Session.logout(ctx) }
                            }
                        }
                        if (linkText.value != null) AskRelink(
                            onYes = { Session.logout(ctx) },    // ссылка остаётся: её заберёт экран подключения
                            onNo = { linkText.value = null },
                        )
                    } else {
                        LinkScreen(prefs, change, linkText)
                    }
                }
            }
        }
    }
}

/** Новую ссылку открыли на уже подключённом телефоне. */
@Composable
private fun AskRelink(onYes: () -> Unit, onNo: () -> Unit) = AlertDialog(
    onDismissRequest = onNo,
    text = { Text(stringResource(R.string.link_again)) },
    confirmButton = { TextButton(onClick = onYes) { Text(stringResource(R.string.yes)) } },
    dismissButton = { TextButton(onClick = onNo) { Text(stringResource(R.string.cancel)) } },
)

// ---------- Подключение: QR-код из /app add ----------

@Composable
fun LinkScreen(prefs: Prefs, change: Int, incoming: MutableState<String?>) {
    val scope = rememberCoroutineScope()
    val ctx = LocalContext.current
    var status by remember { mutableStateOf<String?>(null) }
    var busy by remember { mutableStateOf(false) }
    // почему телефон снова просит подключение: токен отозван или вышли без связи с ботом
    val lost = when (remember(change) { prefs.lost }) {
        Session.LOST_TOKEN -> stringResource(R.string.err_token)
        Session.LOST_OFFLINE -> stringResource(R.string.logout_offline, prefs.device.ifBlank { "…" })
        else -> null
    }

    // Одна дорога для всех способов: камера, фото из галереи, вставка из буфера, нажатие на ссылку.
    fun connect(raw: String) {
        if (busy) return
        val link = parseLink(raw)
        status = when {
            link == null -> ctx.getString(R.string.link_bad_qr)
            !goodUrl(link.url) -> ctx.getString(R.string.err_url)
            else -> null
        }
        if (link == null || status != null) return
        busy = true
        scope.launch {
            try {
                // код из QR сразу меняем на постоянный токен: фото QR-кода потом ничего не открывает
                Session.link(ctx, link.url, Api(link.url, link.token).link())
            } catch (_: ApiError.BadToken) {
                status = ctx.getString(R.string.link_expired)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                status = errText(ctx, e)
            } finally {
                busy = false
            }
        }
    }

    val scanner = rememberLauncherForActivityResult(ScanContract()) { result -> result.contents?.let(::connect) }
    // QR со снимка экрана: команда отправлена с этого же телефона, камерой его не отсканировать
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            val text = QrImage.decode(ctx, uri)
            if (text == null) status = ctx.getString(R.string.link_no_qr) else connect(text)
        }
    }
    LaunchedEffect(incoming.value) {
        incoming.value?.let { incoming.value = null; connect(it) }
    }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text(stringResource(R.string.link_title), style = MaterialTheme.typography.headlineSmall)
        lost?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        Text(stringResource(R.string.link_text))
        val prompt = stringResource(R.string.link_scan_prompt)
        Button(
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
            onClick = {
                scanner.launch(
                    ScanOptions().setDesiredBarcodeFormats(ScanOptions.QR_CODE).setPrompt(prompt)
                        .setBeepEnabled(false).setOrientationLocked(true)
                )
            },
        ) { Text(stringResource(R.string.link_scan)) }
        OutlinedButton(
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
            onClick = {
                val clip = ctx.getSystemService(ClipboardManager::class.java).primaryClip
                val text = clip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(ctx)?.toString()
                if (text.isNullOrBlank()) status = ctx.getString(R.string.link_clip_empty) else connect(text)
            },
        ) { Text(stringResource(R.string.link_paste)) }
        OutlinedButton(
            enabled = !busy,
            modifier = Modifier.fillMaxWidth(),
            onClick = { gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
        ) { Text(stringResource(R.string.link_gallery)) }
        if (busy) {
            CircularProgressIndicator()
            Text(stringResource(R.string.link_checking))
        }
        status?.let { Text(it, color = MaterialTheme.colorScheme.error) }
    }
}

// ---------- Основной экран: вкладки ----------

private enum class Tab(val icon: String, val label: Int) {
    Rates("🏦", R.string.tab_rates),
    Compare("⚖️", R.string.tab_compare),
    Charts("📈", R.string.tab_charts),
    Alerts("🔔", R.string.tab_alerts),
    More("⚙️", R.string.tab_more),
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MainScreen(api: Api, prefs: Prefs, tapped: MutableState<Note?>, onLogout: () -> Unit) {
    var tab by rememberSaveable { mutableStateOf(Tab.Rates) }
    var history by rememberSaveable { mutableStateOf(false) }       // «Сигналы» открыты на истории
    var opened by remember { mutableStateOf<Note?>(null) }          // текст нажатого уведомления над экраном
    var newAlert by rememberSaveable { mutableStateOf<String?>(null) }  // «вид/код»: добавить уведомление из «Курсов»
    var opens by rememberSaveable { mutableIntStateOf(0) }          // открыли по уведомлению: выбор на экранах заново из Prefs
    var askExit by remember { mutableStateOf(false) }
    val app = LocalContext.current.applicationContext
    val scope = rememberCoroutineScope()

    // Новая версия: сами проверяем раз в сутки и только при открытом приложении, показываем карточкой.
    var newVersion by rememberSaveable { mutableStateOf<String?>(null) }
    LifecycleResumeEffect(Unit) {
        val job = scope.launch { AppUpdate.daily(app)?.let { newVersion = it } }
        onPauseOrDispose { job.cancel() }
    }
    /** Сигнал ведёт к своему курсу, остальное в историю, где текст целиком. */
    fun open(n: Note) {
        val place = placeOf(n)
        place.choices.forEach { (name, value) -> prefs.choose(name, value) }
        tab = when (place.screen) {
            Screen.Rates -> Tab.Rates
            Screen.Compare -> Tab.Compare
            Screen.History -> Tab.Alerts
        }
        if (place.screen == Screen.History) history = true
        opened = n.takeIf { place.screen != Screen.History }
        opens++
    }
    LaunchedEffect(tapped.value) {
        tapped.value?.let { tapped.value = null; open(it) }
    }
    AskPush(prefs)
    if (askExit) ExitDialog(onClose = { askExit = false }, onLogout = { askExit = false; onLogout() })

    // Справочник банков нужен трём вкладкам; любимый банк из бота задаёт первый экран
    val catalog = rememberLoad(api, "catalog") { it.sources() to it.me().also { me -> prefs.device = me.device } }
    val screens = rememberSaveableStateHolder()
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text(stringResource(tab.label)) },
                actions = { TextButton(onClick = { askExit = true }) { Text(stringResource(R.string.exit)) } },
            )
        },
        bottomBar = {
            NavigationBar {
                Tab.entries.forEach { t ->
                    NavigationBarItem(
                        selected = t == tab, onClick = { tab = t },
                        icon = { Text(t.icon) }, label = { Text(stringResource(t.label), maxLines = 1) },
                    )
                }
            }
        },
    ) { pad ->
        Column(Modifier.padding(pad).fillMaxSize()) {
            newVersion?.let { v ->
                UpdateBanner(v, onOpen = { newVersion = null; tab = Tab.More }, onClose = { newVersion = null })
            }
            opened?.let { OpenedNote(it) { opened = null } }
            Box(Modifier.weight(1f).fillMaxWidth()) {
                screens.SaveableStateProvider("$tab/$opens") {
                    val d = catalog.data
                    when {
                        tab == Tab.More -> MoreTab(api, prefs) { askExit = true }
                        tab == Tab.Alerts -> AlertsTab(api, d?.first, history, { history = it }, ::open, newAlert, { newAlert = null }) { Loader(catalog) { } }
                        d == null -> Loader(catalog) { }
                        tab == Tab.Rates -> RatesTab(api, prefs, d.first, d.second.favourite) { kind, code ->
                            newAlert = "$kind/$code"
                            history = false
                            tab = Tab.Alerts
                        }
                        tab == Tab.Compare -> CompareTab(api, prefs, d.first)
                        else -> ChartsTab(api, prefs, d.first)
                    }
                }
            }
        }
    }
}

/** Разрешение на уведомления спрашиваем один раз, сразу после подключения; потом только по кнопке в «Ещё».
 *  Заодно бот узнаёт адрес телефона: он мог смениться, пока не было связи. */
@Composable
private fun AskPush(prefs: Prefs) {
    val ctx = LocalContext.current
    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    LaunchedEffect(Unit) {
        if (!Push.built) return@LaunchedEffect
        Push.syncLater(ctx)
        val granted = ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        if (prefs.pushOn && !granted && !prefs.pushAsked) {
            prefs.pushAsked = true
            ask.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
    }
}

/** Текст уведомления, по которому открыли экран. */
@Composable
private fun OpenedNote(n: Note, onClose: () -> Unit) = Card(
    Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp),
    colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.tertiaryContainer),
) {
    Row(Modifier.padding(start = 14.dp, top = 6.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(n.text, Modifier.weight(1f), maxLines = 6, overflow = TextOverflow.Ellipsis)
        val desc = stringResource(R.string.close)
        TextButton(onClick = onClose, modifier = Modifier.semantics { contentDescription = desc }) {
            Text("✕", color = LocalContentColor.current)
        }
    }
}
