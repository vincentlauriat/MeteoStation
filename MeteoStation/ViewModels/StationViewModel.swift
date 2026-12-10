#if os(macOS)
import AppKit
#endif
import Foundation
import SwiftUI

enum PressureTrend {
    case rising, steady, falling

    var symbolName: String {
        switch self {
        case .rising: return "arrow.up.right"
        case .steady: return "arrow.right"
        case .falling: return "arrow.down.right"
        }
    }
}

/// Prévision simple façon console, dérivée de la tendance barométrique sur 3 h.
enum Forecast {
    case sunny, partlyCloudy, rainy, stormy

    var symbolName: String {
        switch self {
        case .sunny: return "sun.max.fill"
        case .partlyCloudy: return "cloud.sun.fill"
        case .rainy: return "cloud.rain.fill"
        case .stormy: return "cloud.heavyrain.fill"
        }
    }

    var label: String {
        switch self {
        case .sunny: return "Ensoleillé"
        case .partlyCloudy: return "Variable"
        case .rainy: return "Pluvieux"
        case .stormy: return "Orageux"
        }
    }
}

/// Origine des mesures : la console pousse vers ce Mac, ou un relais (Pi) les stocke.
enum DataSource: String, CaseIterable, Identifiable {
    case local, relay
    var id: String { rawValue }
}

struct PressurePoint: Identifiable {
    let id = UUID()
    let date: Date
    let hpa: Double
}

@MainActor
final class StationViewModel: ObservableObject {
    @Published private(set) var current: WeatherReading?
    @Published private(set) var status: ListenerStatus = .stopped
    @Published private(set) var lastReceived: Date?
    @Published private(set) var lastRawRequest = ""
    @Published private(set) var pressureChart: [PressurePoint] = []

    @Published var demoMode = false {
        didSet { if demoMode { applyDemo() } else if isDemoData { clearDemo() } }
    }

    @Published var port: Int {
        didSet {
            guard port != oldValue else { return }
            UserDefaults.standard.set(port, forKey: "listenPort")
            restartListener()
        }
    }

    /// Canal affiché dans la zone IN ; suivi par sa clé et non par sa position,
    /// qui change quand un capteur cesse d'émettre.
    @Published private var selectedChannelKey: String?

    /// Noms donnés aux capteurs additionnels (clé de canal → pièce).
    @Published var channelNames: [String: String] {
        didSet { UserDefaults.standard.set(channelNames, forKey: "channelNames") }
    }

    @Published private(set) var relayStatus: RelayStatus = .stopped

    @Published var dataSource: DataSource {
        didSet {
            guard dataSource != oldValue else { return }
            UserDefaults.standard.set(dataSource.rawValue, forKey: "dataSource")
            startSource()
        }
    }

    /// Adresse du relais, ex. `http://raspcorse:8650` (nom Tailscale) ou `http://100.x.y.z:8650`.
    @Published var relayAddress: String {
        didSet {
            guard relayAddress != oldValue else { return }
            UserDefaults.standard.set(relayAddress, forKey: "relayAddress")
            if dataSource == .relay { startSource() }
        }
    }

    private let listener = StationListener()
    private let relay = RelayClient()
    private let store = HistoryStore()
    private var isDemoData = false

    /// Capteur additionnel affiché dans la zone IN (bouton CHANNEL).
    var selectedChannel: ChannelReading? {
        guard let channels = current?.channels, !channels.isEmpty else { return nil }
        return channels.first { $0.key == selectedChannelKey } ?? channels[0]
    }

    func cycleChannel() {
        guard let channels = current?.channels, let selected = selectedChannel,
              let index = channels.firstIndex(of: selected)
        else { return }
        selectedChannelKey = channels[(index + 1) % channels.count].key
    }

    /// Nom de la pièce, ou « Canal N » si aucun nom n'est saisi.
    func name(of channel: ChannelReading) -> String {
        let name = channelNames[channel.key]?.trimmingCharacters(in: .whitespaces) ?? ""
        return name.isEmpty ? channel.label : name
    }

    /// Tendance d'une grandeur vs il y a `hours` heures (flèches de la console).
    func trend(of keyPath: KeyPath<WeatherReading, Double?>,
               hours: Double = 1, threshold: Double) -> PressureTrend? {
        guard store.readings.count > 1,
              let now = current?[keyPath: keyPath],
              let before = store.reading(closestTo: hours)?[keyPath: keyPath]
        else { return nil }
        let delta = now - before
        if delta > threshold { return .rising }
        if delta < -threshold { return .falling }
        return .steady
    }

    struct TodayStats {
        var tempMin: Double?
        var tempMax: Double?
        var humidityMin: Double?
        var humidityMax: Double?
        var gustMax: Double?
        var pressureMin: Double?
        var pressureMax: Double?
    }

    /// Min/max du jour (bouton MAX/MIN de la console).
    var todayStats: TodayStats {
        let calendar = Calendar.current
        var today = store.readings.filter { calendar.isDateInToday($0.date) }
        if let current, calendar.isDateInToday(current.date) { today.append(current) }
        let temps = today.compactMap(\.tempC)
        let hums = today.compactMap(\.humidity)
        let gusts = today.compactMap(\.windGustKmh)
        let pressures = today.compactMap(\.pressureHpa)
        return TodayStats(tempMin: temps.min(), tempMax: temps.max(),
                          humidityMin: hums.min(), humidityMax: hums.max(),
                          gustMax: gusts.max(),
                          pressureMin: pressures.min(), pressureMax: pressures.max())
    }

    var localIP: String { NetworkInfo.primaryIPv4() ?? "IP introuvable" }

    var pressureTrend: PressureTrend? {
        guard let now = current?.pressureHpa,
              let before = store.reading(closestTo: 3)?.pressureHpa,
              store.readings.count > 1
        else { return isDemoData ? .steady : nil }
        let delta = now - before
        if delta > 1 { return .rising }
        if delta < -1 { return .falling }
        return .steady
    }

    var forecast: Forecast {
        guard let trend = pressureTrend else { return .partlyCloudy }
        switch trend {
        case .rising: return .sunny
        case .steady: return .partlyCloudy
        case .falling:
            if let now = current?.pressureHpa, now < 1000 { return .stormy }
            return .rainy
        }
    }

    init() {
        let saved = UserDefaults.standard.integer(forKey: "listenPort")
        port = (1...65535).contains(saved) ? saved : 8642
        #if os(macOS)
        dataSource = DataSource(rawValue: UserDefaults.standard.string(forKey: "dataSource") ?? "") ?? .local
        #else
        // iOS suspend les apps en arrière-plan : l'iPhone ne peut pas servir d'écoute, il lit le relais.
        dataSource = .relay
        #endif
        relayAddress = UserDefaults.standard.string(forKey: "relayAddress") ?? ""
        channelNames = UserDefaults.standard.dictionary(forKey: "channelNames") as? [String: String] ?? [:]

        store.load()
        if let last = store.readings.last {
            current = last
            lastReceived = last.date
        }
        refreshChart()

        listener.onReading = { [weak self] params, raw in
            Task { @MainActor in self?.ingest(params: params, raw: raw) }
        }
        listener.onStatus = { [weak self] status in
            Task { @MainActor in self?.status = status }
        }
        relay.onReadings = { [weak self] items in
            self?.ingestRelay(items)
        }
        relay.onStatus = { [weak self] status in
            self?.relayStatus = status
        }
        startSource()

        #if os(macOS)
        // Au réveil, rattraper tout de suite ce que le relais a reçu pendant la veille.
        NSWorkspace.shared.notificationCenter.addObserver(
            forName: NSWorkspace.didWakeNotification, object: nil, queue: .main
        ) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self, self.dataSource == .relay else { return }
                self.startSource()
            }
        }

        NotificationCenter.default.addObserver(
            forName: NSApplication.willTerminateNotification, object: nil, queue: .main
        ) { [store] _ in
            store.saveNow()
        }
        #endif
    }

    /// App de nouveau au premier plan (iOS) : reprendre le relais et rattraper
    /// l'absence — seulement après un vrai passage en arrière-plan (pas après le
    /// centre de contrôle ou une bannière, ni au lancement où init l'a déjà démarré).
    func becameActive() {
        guard pausedInBackground else { return }
        pausedInBackground = false
        if dataSource == .relay { startSource() }
    }

    /// App en arrière-plan (iOS) : sauver l'historique et cesser d'interroger le relais.
    func movedToBackground() {
        pausedInBackground = true
        relay.stop()
        store.saveNow()
    }

    private var pausedInBackground = false

    func restartListener() {
        guard dataSource == .local, (1...65535).contains(port) else { return }
        listener.start(port: UInt16(port))
    }

    /// URL du relais normalisée (schéma http par défaut), nil si invalide.
    var relayURL: URL? {
        var text = relayAddress.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return nil }
        if !text.contains("://") { text = "http://" + text }
        guard let url = URL(string: text), url.host != nil else { return nil }
        return url
    }

    private func startSource() {
        switch dataSource {
        case .local:
            relay.stop()
            restartListener()
        case .relay:
            listener.stop()
            guard let url = relayURL else {
                relay.fail("Adresse du relais à renseigner dans les réglages")
                return
            }
            relay.start(baseURL: url, since: store.readings.last?.date)
        }
    }

    private func ingestRelay(_ items: [RelayClient.Item]) {
        let readings = items.compactMap { item in
            WeatherReading(wuParams: item.p, date: Date(timeIntervalSince1970: item.t))
        }
        guard let latest = readings.last else { return }
        if isDemoData {
            demoMode = false
            isDemoData = false
        }
        store.merge(readings)
        if let newest = store.readings.last, newest.date >= (current?.date ?? .distantPast) {
            current = newest
            lastReceived = newest.date
        }
        lastRawRequest = "relais · " + latest.raw
            .sorted { $0.key < $1.key }
            .map { "\($0.key)=\($0.value)" }
            .joined(separator: "&")
        refreshChart()
    }

    private func ingest(params: [String: String], raw: String) {
        lastRawRequest = raw
        guard let reading = WeatherReading(wuParams: params) else { return }
        if isDemoData {
            demoMode = false
            isDemoData = false
        }
        current = reading
        lastReceived = reading.date
        store.append(reading)
        refreshChart()
    }

    private func refreshChart() {
        pressureChart = store.recent(hours: 24).compactMap { reading in
            reading.pressureHpa.map { PressurePoint(date: reading.date, hpa: $0) }
        }
    }

    // MARK: - Mode démo (aperçu du look tant que la station n'envoie rien)

    private func applyDemo() {
        guard store.readings.isEmpty || current == nil || isDemoData else {
            // De vraies données existent déjà : ne pas les écraser.
            demoMode = false
            return
        }
        isDemoData = true
        var demo = WeatherReading(date: Date())
        demo.tempC = 21.4
        demo.humidity = 58
        demo.dewPointC = 12.9
        demo.windChillC = 21.4
        demo.windDirDegrees = 225
        demo.windSpeedKmh = 11.2
        demo.windGustKmh = 18.7
        demo.rainRateMmPerHour = 0
        demo.rainDayMm = 2.4
        demo.rainWeekMm = 8.6
        demo.rainMonthMm = 24.2
        demo.rainYearMm = 412
        demo.uvIndex = 5
        demo.solarRadiation = 612
        demo.pressureHpa = 1017.2
        demo.indoorTempC = 23.1
        demo.indoorHumidity = 47
        demo.channels = [
            ChannelReading(key: "ch1", label: "Canal 1", temperatureC: 18.2, humidity: 61, moisturePercent: nil),
            ChannelReading(key: "ch2", label: "Canal 2", temperatureC: 16.9, humidity: 72, moisturePercent: nil),
            ChannelReading(key: "soil1", label: "Sol 1", temperatureC: 17.5, humidity: nil, moisturePercent: 34),
        ]
        current = demo
        lastReceived = demo.date

        let now = Date()
        pressureChart = stride(from: -24.0, through: 0, by: 0.25).map { hours in
            PressurePoint(date: now.addingTimeInterval(hours * 3600),
                          hpa: 1015 + 3 * sin((hours + 24) / 6))
        }
    }

    private func clearDemo() {
        isDemoData = false
        current = nil
        lastReceived = nil
        refreshChart()
    }
}
