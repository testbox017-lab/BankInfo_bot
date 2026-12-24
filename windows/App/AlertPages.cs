using System.Windows;
using System.Windows.Controls;
using BotApp.Core;

namespace BotApp.Win;

/// <summary>Сигналы: уведомления о курсе, те же, что в боте.</summary>
public class AlertsPage(Shell shell, BotApi api) : CatalogPage(shell, api)
{
    protected override UIElement Build(Catalog cat)
    {
        Body.Content = new Loader<BankSettings>(Api, (a, ct) => a.Settings(ct), Render);
        return new StackPanel();
    }

    private UIElement Render(BankSettings s)
    {
        var all = s.Alerts ?? [];
        return Ui.Narrow(Ui.Column(12,
            all.Count == 0 ? Ui.Text("Сигналов пока нет. Добавьте первый: выберите банк, валюту и порог.")
                : Ui.Card(Ui.Table([3, 1], all.Select(a => (new UIElement?[]
                {
                    Ui.Column(2, Ui.Text(a.Label, 15), a.Night ? Ui.Small("🌙 Сработало в тихие часы, придёт после них") : null), Delete(a),
                }, (Action?)null)))),
            Ui.Button("➕ Добавить сигнал", () => { if (NewAlertDialog.Run(Api, Cat!)) Reload(); }, accent: true),
            Ui.Small("Сообщения приходят в Telegram, на телефон и на этот ПК, пока приложение в трее. «±%» — каждый раз, когда курс изменится на столько; «≥» и «≤» — один раз, когда дойдёт до порога.")));
    }

    private Button Delete(AlertItem a)
    {
        var b = Ui.Button("🗑 Удалить", () =>
        {
            if (AskDialog.Run($"Удалить сигнал?\n{a.Label}", async () => { await Api.DeleteAlert(a.Id); return ""; })) Reload();
        });
        System.Windows.Automation.AutomationProperties.SetName(b, "Удалить: " + a.Label);
        return b;
    }
}

/// <summary>Новый сигнал в одном окне: за чем следить, что сейчас и порог.</summary>
public class NewAlertDialog
{
    private const string Bank = "bank", Best = "best";
    private readonly BotApi _api;
    private readonly Catalog _cat;
    private readonly BankSettings _s;
    private readonly FormDialog _form;
    private readonly ContentControl _top = new() { Focusable = false }, _percents = new() { Focusable = false }, _error = new() { Focusable = false };
    private readonly TextBlock _now = Ui.Text("", 16, bold: true), _plan = Ui.Text("");
    private readonly TextBox _text = Ui.Input("", 14, 160);
    private string _what, _source, _best, _code, _side = "sale";
    private bool _pct;
    private decimal? _value;
    private int _asked;

    /// <summary>true — сигнал отправлен боту. kind и code — что выбрать сразу.</summary>
    public static bool Run(BotApi api, Catalog cat, string kind = "", string code = "")
    {
        // из чего собирать сигнал, говорят настройки; без связи добавить его всё равно нельзя
        NewAlertDialog? d = null;
        var state = new ContentControl { Focusable = false, Content = Ui.Text("Загрузка…") };
        var wait = new FormDialog("Новый сигнал", state);
        async void Load()
        {
            try { d = new NewAlertDialog(api, cat, await api.Settings(), kind, code); }
            catch (ApiError e) { state.Content = Ui.Error(e.Message); return; }
            wait.Close();
        }
        wait.Loaded += (_, _) => Load();
        wait.Ask();
        return d != null && d.Ask();
    }

    private NewAlertDialog(BotApi api, Catalog cat, BankSettings s, string kind, string code)
    {
        (_api, _cat, _s, _code) = (api, cat, s, code);
        _what = (s.Assets ?? []).Any(a => a.Kind == kind) ? kind : Bank;
        _source = (cat.Sources.FirstOrDefault(x => x.Id == kind) ?? cat.Sources.First()).Id;
        _best = s.Best is { Count: > 0 } b ? b[0].Kind : "";
        _text.TextChanged += (_, _) => Plan();
        System.Windows.Automation.AutomationProperties.SetName(_text, "Порог");
        _form = new FormDialog("Новый сигнал", Ui.Column(10, _top, _now, _percents, _plan, _error), "Дальше", Check);
        Fill();
    }

    private Asset? Asset => (_s.Assets ?? []).FirstOrDefault(a => a.Kind == _what);
    private bool Percent => _pct && _what != Best;   // для лучшего курса бот умеет только порог
    private string Unit => Asset?.Unit ?? "₴";
    private bool Sided => Asset == null && !(_what == Bank && _cat.Sources.First(s => s.Id == _source).Kind == "official");
    private AlertTarget Target => new(Asset?.Kind ?? (_what == Best ? _best : _source), _code, Sided ? _side : "sale");

    private async void Fill()
    {
        _error.Content = null;
        if (_what != Bank)
        {
            Show(Asset is { } a ? (a.Codes ?? []).Select(c => (c.Code, c.Title)).ToList() : (_s.BestCcys ?? []).Select(c => (c, c)).ToList());
            return;
        }
        var source = _source;
        // пока курсы банка не загрузились — общий список
        Show(_cat.Compare!.Select(c => c.Code).Append(_code).Where(c => c != "").Distinct().Select(c => (c, c)).ToList());
        try
        {
            var own = ((await _api.Rates(source)).Rates ?? []).Select(r => (r.Code, r.Code)).ToList();
            if (_what == Bank && _source == source && own.Count > 0) Show(own);
        }
        catch (ApiError) { }
    }

    private void Show(List<(string Id, string Title)> codes)
    {
        if (codes.Count == 0) return;
        if (codes.All(c => c.Id != _code)) _code = codes[0].Id;
        var kinds = new[] { (Bank, "🏦 Банк"), (Best, "⭐ Лучший курс") }.Concat((_s.Assets ?? []).Select(a => (a.Kind, a.Kind == "metal" ? "🥇 Металлы" : "₿ Крипто")));
        _top.Content = Ui.Column(8,
            Ui.Chips(kinds, _what, w => { _what = w; _text.Text = ""; Fill(); }),
            Ui.Row(12,
                _what == Bank ? Ui.Field("Банк", Ui.Pick(_cat.Sources.Select(s => (s.Id, s.Short)), _source, s => { _source = s; Fill(); }))
                    : _what == Best ? Ui.Field("Вид курса", Ui.Pick((_s.Best ?? []).Select(b => (b.Kind, b.Title)), _best, b => { _best = b; Now(); })) : null,
                Ui.Field(Asset == null ? "Валюта" : "Что", Ui.Pick(codes, _code, c => { _code = c; _text.Text = ""; Now(); }))),
            !Sided ? null : Ui.Chips(_what == Best ? [("sale", "Купить дешевле"), ("buy", "Продать дороже")] : [("sale", "Продажа банком"), ("buy", "Покупка банком")],
                _side, v => { _side = v; Now(); }));
        Now();
    }

    /// <summary>Что сейчас: рядом с этим числом выбирают порог.</summary>
    private async void Now()
    {
        var mine = ++_asked;
        _value = null;
        _error.Content = null;
        Ui.Set(_now, "Сейчас: …");
        Threshold();
        try
        {
            var v = await _api.AlertValue(Target);
            if (mine != _asked) return;
            _value = v;
            Ui.Set(_now, $"Сейчас: {Num.Rate(v)} {Unit}");
        }
        catch (ApiError e) { if (mine == _asked) Ui.Set(_now, "Сейчас: — (" + e.Message + ")"); }
        Plan();
    }

    private void Threshold()
    {
        if (_text.Parent is Panel p) p.Children.Remove(_text);
        var unit = Ui.Text(Percent ? "%" : Unit);
        unit.VerticalAlignment = VerticalAlignment.Center;
        _percents.Content = Ui.Column(8,
            _what == Best ? null : Ui.Chips([(false, "Дойдёт до"), (true, "Изменится на %")], _pct, v => { _pct = v; _text.Text = ""; Threshold(); Plan(); }),
            Ui.Row(8, _text, unit),
            Percent ? Ui.Buttons([.. new[] { "0.5", "1", "2", "5" }.Select(x => Ui.Button(x + "%", () => _text.Text = x))]) : null);
        _text.Margin = new Thickness(0);
    }

    private void Plan()
    {
        _error.Content = null;
        Ui.Set(_plan, Num.Amount(_text.Text) is { } n ? Rules.Plan(n, _value, Percent) ?? "" : "");
    }

    private bool Check()
    {
        if (Num.Amount(_text.Text) != null) return true;
        _error.Content = Ui.Error(Percent ? "Введите, на сколько процентов." : "Введите порог, например 41.85.");
        _text.Focus();
        return false;
    }

    private bool Ask()
    {
        _form.Loaded += (_, _) => _text.Focus();
        if (!_form.Ask()) return false;
        var number = Num.Amount(_text.Text)!.Value;
        var threshold = Num.Plain(number) + (Percent ? "%" : "");
        var t = Target;
        var about = Asset?.Codes?.FirstOrDefault(c => c.Code == _code)?.Title
            ?? $"{(_what == Best ? _s.Best!.First(b => b.Kind == _best).Title : _cat.Sources.First(s => s.Id == _source).Title)}, {_code}"
            + (!Sided ? "" : _what == Best ? _side == "sale" ? ", купить дешевле" : ", продать дороже" : _side == "sale" ? ", продажа" : ", покупка");
        return AskDialog.Run($"Добавить сигнал?\n{about}\n{Rules.Plan(number, _value, Percent) ?? "Порог: " + threshold}",
            async () => { await _api.AddAlert(t, threshold); return "Сигнал добавлен."; });
    }
}

/// <summary>Ежедневная сводка и тихие часы: те же настройки, что в боте. Уходят одной кнопкой «Сохранить».</summary>
public class DigestPage : UserControl
{
    private readonly BotApi _api;
    private readonly Loader<BankSettings> _loader;

    public DigestPage(BotApi api)
    {
        _api = api;
        Content = _loader = new Loader<BankSettings>(api, (a, ct) => a.Settings(ct), Render);
    }

    private UIElement Render(BankSettings s)
    {
        var d = new DigestDraft(s);
        var daily = s.Daily ?? new();
        var note = new ContentControl { Focusable = false };
        var last = new ContentControl { Focusable = false };
        bool Toggle(HashSet<string> set, string id, bool on)
        {
            var ok = DigestDraft.Toggle(set, id, on);
            last.Content = ok ? null : Ui.Error("Хотя бы один пункт должен остаться.");
            return ok;
        }
        var times = Enumerable.Range(0, 96).Select(i => $"{i / 4:00}:{i % 4 * 15:00}").Append(d.Time).Distinct().Order(StringComparer.Ordinal).Select(t => (t, t));
        var more = Ui.Column(10,
            Ui.Field("Время (киевское)", Ui.Pick(times, d.Time, t => d.Time = t)),
            Ui.Check("Только по будням", d.Weekdays, v => d.Weekdays = v),
            Ui.Column(4, Ui.Text("Что в сводке", 13), Ui.Toggles((daily.SourceOptions ?? []).Select(o => (o.Id, o.Title, d.Sources.Contains(o.Id))), (id, on) => Toggle(d.Sources, id, on))),
            Ui.Column(4, Ui.Text("Валюты", 13), Ui.Toggles((daily.CcyOptions ?? []).Select(c => (c, c, d.Ccys.Contains(c))), (id, on) => Toggle(d.Ccys, id, on))), last);
        more.Visibility = d.On ? Visibility.Visible : Visibility.Collapsed;
        var hours = Enumerable.Range(0, 24).Select(h => (h, $"{h:00}:00")).ToList();
        var quiet = Ui.Row(12, Ui.Field("С", Ui.Pick(hours, d.From, h => d.From = h)), Ui.Field("До", Ui.Pick(hours, d.To, h => d.To = h)));
        quiet.Visibility = d.QuietOn ? Visibility.Visible : Visibility.Collapsed;

        void Save()
        {
            var changes = d.Changes();
            note.Content = d.Error is { } e ? Ui.Error(e) : changes.Count == 0 ? Ui.Small("Ничего не изменено.") : null;
            if (note.Content != null) return;
            if (AskDialog.Run("Сохранить сводку и тихие часы? В боте они изменятся сразу.", async () => { await _api.Save(changes); return "Сохранено."; })) _loader.Reload();
        }
        return Ui.Narrow(Ui.Column(12,
            Ui.Card(Ui.Column(10, Ui.Title("☀️ Ежедневная сводка"),
                Ui.Check("Присылать каждый день", d.On, v => { d.On = v; more.Visibility = v ? Visibility.Visible : Visibility.Collapsed; }), more)),
            Ui.Card(Ui.Column(10, Ui.Title("🌙 Тихие часы"),
                Ui.Check("Не присылать сигналы о курсе", d.QuietOn, v => { d.QuietOn = v; quiet.Visibility = v ? Visibility.Visible : Visibility.Collapsed; }), quiet,
                Ui.Small("Что сработает в это время, придёт после тихих часов. Сводка приходит в своё время. Время киевское."))),
            note, Ui.Button("Сохранить", Save, accent: true)));
    }
}
