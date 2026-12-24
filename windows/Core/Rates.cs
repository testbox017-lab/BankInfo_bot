using System.Globalization;
using System.Text.RegularExpressions;

namespace BotApp.Core;

/// <summary>Числа и время — как в боте: «1 234.50», «▲0.15», время всегда киевское.</summary>
public static partial class Num
{
    private const char Nbsp = '\u00A0';
    private static readonly TimeZoneInfo Kyiv = TimeZoneInfo.FindSystemTimeZoneById("Europe/Kyiv");
    private static readonly NumberFormatInfo Format = new() { NumberGroupSeparator = Nbsp.ToString(), NumberDecimalSeparator = "." };

    public static string Money(decimal v, int places = 2) => Math.Round(v, places, MidpointRounding.AwayFromZero).ToString("N" + places, Format);

    /// <summary>Курс: 2 знака, для дешёвых валют (иена) 4.</summary>
    public static string Rate(decimal v) => Money(v, Math.Abs(v) < 1 ? 4 : 2);

    /// <summary>Цена монеты: у дешёвых монет четыре значащие цифры, иначе вместо цены были бы нули.</summary>
    public static string Coin(decimal v)
    {
        var a = Math.Abs(v);
        if (a == 0 || a >= 1) return Money(v);
        var zeros = 0;
        for (; a < 0.1m; a *= 10) zeros++;
        return Math.Round(v, Math.Min(28, zeros + 4), MidpointRounding.AwayFromZero).ToString("0.############################", CultureInfo.InvariantCulture);
    }

    /// <summary>«▲0.15», «▼0.0021» или null, если курс не изменился или сравнить не с чем.</summary>
    public static string? Change(decimal? v, string suffix = "")
    {
        if (v is not { } d || d == 0) return null;
        return (d > 0 ? "▲" : "▼") + Money(Math.Abs(d), Math.Abs(d) >= 0.01m ? 2 : 4) + suffix;
    }

    public static DateTimeOffset InKyiv(DateTimeOffset at) => TimeZoneInfo.ConvertTime(at, Kyiv);

    /// <summary>«14:30», не сегодня — «19.12 14:30».</summary>
    public static string Time(DateTimeOffset at, DateTimeOffset now)
    {
        var t = InKyiv(at);
        return t.ToString(t.Date == InKyiv(now).Date ? "HH:mm" : "dd.MM HH:mm", CultureInfo.InvariantCulture);
    }

    public static string? Time(string? iso) => iso == null ? null
        : DateTimeOffset.TryParse(iso, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var at) ? Time(at, DateTimeOffset.Now) : iso;

    /// <summary>«2026-12-23» или время с датой → «23.12.2026».</summary>
    public static string Date(string iso) => iso.Length >= 10 && DateOnly.TryParseExact(iso[..10], "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out var d)
        ? d.ToString("dd.MM.yyyy", CultureInfo.InvariantCulture) : iso;

    [GeneratedRegex(@"^([0-9]{1,12}(\.[0-9]*)?|\.[0-9]+)$")]
    private static partial Regex AmountRe();

    /// <summary>Сумма из поля ввода: «1 000,50» → 1000.50; мусор, ноль и слишком большое → null.</summary>
    public static decimal? Amount(string text)
    {
        var clean = string.Concat(text.Where(c => !char.IsWhiteSpace(c))).Replace(',', '.');
        return AmountRe().IsMatch(clean) && decimal.TryParse(clean, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out var v) && v > 0 ? v : null;
    }

    /// <summary>Число для бота: «42.5».</summary>
    public static string Plain(decimal v) => v.ToString("0.############################", CultureInfo.InvariantCulture);

    /// <summary>Пересчёт суммы: Sell — клиент продаёт валюту (курс покупки), Buy — покупает (курс продажи).
    /// inUah — сумма в гривнах, результат в валюте; иначе наоборот.</summary>
    public static (decimal Sell, decimal Buy)? Convert(decimal amount, decimal buy, decimal sale, bool inUah) =>
        buy <= 0 || sale <= 0 ? null : inUah ? (amount / buy, amount / sale) : (amount * buy, amount * sale);
}

public static class Rules
{
    public const string AllCash = "all_cash", AllCard = "all_card";

    /// <summary>Свои валюты и остальные, порядок как у банка. Свои не выбраны или у банка их нет: видны все.</summary>
    public static (List<Rate> Top, List<Rate> Others) SplitMine(List<Rate> rates, ICollection<string> mine)
    {
        var top = rates.Where(r => mine.Contains(r.Code)).ToList();
        return top.Count == 0 ? (rates, []) : (top, rates.Where(r => !mine.Contains(r.Code)).ToList());
    }

    /// <summary>Пороги моих уведомлений для этого графика. У «всех банков» на графике продажа, поэтому и пороги только продажи.</summary>
    public static List<decimal> Marks(List<AlertItem>? alerts, string source, string ccy)
    {
        var kind = source switch { AllCash => "best_cash", AllCard => "best_card", _ => source };
        return (alerts ?? []).Where(a => a.Kind == kind && a.Ccy == ccy && (kind == source || a.Side == "sale"))
            .Select(a => a.Target).OfType<decimal>().Distinct().Order().ToList();
    }

    /// <summary>Границы графика вместе с порогами. Далёкий порог не входит: ради него линия курса сплющилась бы.</summary>
    public static (double Low, double High) PlotRange(double low, double high, IEnumerable<double> marks)
    {
        var room = Math.Max((high - low) * 1.5, high * 0.02);
        var near = marks.Where(m => m >= low - room && m <= high + room).ToList();
        return (near.Append(low).Min(), near.Append(high).Max());
    }

    /// <summary>Круглые отметки оси от lo до hi, не больше max штук.</summary>
    public static List<double> Ticks(double lo, double hi, int max = 5)
    {
        if (!(hi > lo) || max < 2) return [lo];
        var raw = (hi - lo) / max;
        var mag = Math.Pow(10, Math.Floor(Math.Log10(raw)));
        var step = new[] { 1, 2, 2.5, 5, 10 }.Select(x => x * mag).First(x => x >= raw * 0.999);
        var from = (long)Math.Ceiling(lo / step - 1e-9);
        var to = (long)Math.Floor(hi / step + 1e-9);
        return Enumerable.Range(0, (int)(to - from + 1)).Select(i => (from + i) * step).ToList();
    }

    /// <summary>Курс линии в момент t: последний записанный до него (курс держится, пока банк его не сменит).</summary>
    public static double? At(Line line, double t) => (line.Points ?? []).LastOrDefault(p => p[0] <= t)?[1];

    /// <summary>Что произойдёт с таким порогом. null: курс ещё не загрузился или уже такой.</summary>
    public static string? Plan(decimal number, decimal? now, bool percent) =>
        percent ? $"Буду сообщать о каждом изменении на {Num.Plain(number)}%."
        : now == null || number == now ? null
        : $"Сообщу один раз, когда курс {(number > now ? "поднимется" : "опустится")} до {Num.Rate(number)}.";
}

/// <summary>Правка сводки и тихих часов: что изменено, уходит в бот одним запросом.</summary>
public class DigestDraft(BankSettings s)
{
    private readonly Daily _was = s.Daily ?? new();

    public bool On { get; set; } = s.Daily?.Time != null;
    public string Time { get; set; } = s.Daily?.Time ?? "09:00";
    public bool Weekdays { get; set; } = s.Daily?.Weekdays ?? false;
    public HashSet<string> Sources { get; } = [.. s.Daily?.Sources ?? []];
    public HashSet<string> Ccys { get; } = [.. s.Daily?.Ccys ?? []];
    public bool QuietOn { get; set; } = s.Quiet != null;
    public int From { get; set; } = s.Quiet?[0] ?? 23;
    public int To { get; set; } = s.Quiet?[1] ?? 8;

    /// <summary>Нажать пункт; последний выключить нельзя: пустую сводку бот не делает.</summary>
    public static bool Toggle(HashSet<string> set, string id, bool on)
    {
        if (!on && set.Count == 1 && set.Contains(id)) return false;
        if (on) set.Add(id); else set.Remove(id);
        return true;
    }

    public string? Error => QuietOn && From == To ? "Начало и конец тихих часов должны отличаться." : null;

    public Dictionary<string, object?> Changes()
    {
        var c = new Dictionary<string, object?>();
        if ((On ? Time : null) != _was.Time) c["daily_time"] = On ? Time : null;
        if (Weekdays != _was.Weekdays) c["weekdays"] = Weekdays;
        if (!Sources.SetEquals(_was.Sources ?? [])) c["digest_sources"] = (_was.SourceOptions ?? []).Select(o => o.Id).Where(Sources.Contains).ToList();
        if (!Ccys.SetEquals(_was.Ccys ?? [])) c["digest_ccys"] = (_was.CcyOptions ?? []).Where(Ccys.Contains).ToList();
        int[]? quiet = QuietOn ? [From, To] : null;
        if (!(quiet ?? []).SequenceEqual(s.Quiet ?? [])) c["quiet"] = quiet;
        return c;
    }
}
