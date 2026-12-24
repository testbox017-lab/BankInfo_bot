namespace BotApp.Core;

/// <summary>Своё у приложения «Курсы банков»: имена, бот, виды сообщений. Всё, что в папках Shared, одинаково во всех
/// приложениях ботов и берёт отличия отсюда.</summary>
public static class Brand
{
    public const string Title = "Курсы банков";

    /// <summary>Имя .exe (AssemblyName в App.csproj).</summary>
    public const string Exe = "BankInfo";

    /// <summary>packId установщика. После первого выпуска не менять: иначе встанет вторая копия.</summary>
    public const string PackId = "Lab.BankInfo";

    /// <summary>Папка настроек в %APPDATA%, имя автозапуска и единственного экземпляра.</summary>
    public const string DataName = "LabBankInfo";

    /// <summary>Протокол приложения: нажатие на уведомление открывает его экран.</summary>
    public const string Scheme = "bankinfopc";

    public const string Repo = "https://github.com/testbox017-lab/bankinfo_bot";

    /// <summary>Схема ссылки подключения из бота: bankinfo://link?t=…</summary>
    public const string LinkScheme = "bankinfo";

    /// <summary>Команда боту, которая даёт ссылку, и что она разрешает.</summary>
    public const string AddCommand = "/app add ПК";
    public const string AddNote = "Команда — в личном чате с ботом @pBankInfo_bot.";

    /// <summary>В ссылке есть и адрес Tailscale, а не только Funnel.</summary>
    public static readonly bool HasTailscale = false;

    /// <summary>У бота два уровня доступа: только просмотр (/app add) и изменения (/app full).</summary>
    public static readonly bool HasLevels = false;

    /// <summary>Сколько секунд /events ждёт новое сообщение; 0 — спрашивать раз в 30 с.</summary>
    public static readonly int LongPoll = 0;

    /// <summary>Добавка ко всем запросам (язык ответов), например "lang=ru".</summary>
    public static readonly string Query = "lang=ru";

    public static readonly Cat[] Cats =
    [
        new("rate", "🎯", "Сигналы о курсе", Alarm: true),
        new("digest", "☀️", "Ежедневная сводка"),
        new("news", "📣", "Объявления бота"),
    ];

    public const string AlarmNote = "Это сигналы о курсе, которые вы задали. В тихие часы бот их не присылает.";
}
