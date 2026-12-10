import SwiftUI

/// Liste des capteurs additionnels (bande HISTORY, vue compacte iPhone).
struct ChannelListView: View {
    @EnvironmentObject private var model: StationViewModel
    let channels: [ChannelReading]

    var body: some View {
        ForEach(channels) { channel in
            HStack(spacing: 8) {
                Text(model.name(of: channel))
                    .font(.system(size: 11, weight: .semibold, design: .rounded))
                    .foregroundStyle(ConsoleTheme.label)
                    .lineLimit(1)
                Spacer()
                if let t = channel.temperatureC {
                    LCDDigits(value: Format.temp(t, imperial: false), size: 14, unit: "°C")
                }
                if let h = channel.humidity {
                    LCDDigits(value: Format.percent(h), size: 14,
                              color: ConsoleTheme.digitBlue, unit: "%")
                }
                if let m = channel.moisturePercent {
                    LCDDigits(value: Format.percent(m), size: 14,
                              color: ConsoleTheme.digitTeal, unit: "% sol")
                }
            }
        }
    }
}

/// Réglages (macOS et iOS) : nom de la pièce de chaque capteur reçu.
struct ChannelNamesSection: View {
    @EnvironmentObject private var model: StationViewModel

    var body: some View {
        Section {
            if let channels = model.current?.channels, !channels.isEmpty {
                ForEach(channels) { channel in
                    LabeledContent(channel.badge) {
                        TextField(channel.label, text: Binding(
                            get: { model.channelNames[channel.key] ?? "" },
                            set: { model.channelNames[channel.key] = $0 }
                        ), prompt: Text(channel.label))
                        .labelsHidden()
                        .multilineTextAlignment(.trailing)
                    }
                }
            } else {
                Text("Aucun capteur additionnel reçu pour l'instant.")
                    .foregroundStyle(.secondary)
            }
        } header: {
            Text("Capteurs additionnels")
        } footer: {
            Text("Nom affiché à la place du numéro de canal, sur cet appareil.")
        }
    }
}
