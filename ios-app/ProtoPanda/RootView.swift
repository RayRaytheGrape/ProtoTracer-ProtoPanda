import SwiftUI

struct RootView: View {
    @EnvironmentObject var head: HeadFinder

    var body: some View {
        ZStack {
            Color.ppBackground.ignoresSafeArea()
            switch head.state {
            case .found(let url):
                HeadWebView(base: url,
                            onLost: { head.search() },
                            onSearch: { head.search() },
                            onChangeAddress: { head.state = .notFound })
                    .ignoresSafeArea()
            case .searching:
                SearchingView()
            case .notFound:
                NotFoundView()
            }
        }
        .task { head.search() }
    }
}

struct SearchingView: View {
    var body: some View {
        VStack(spacing: 18) {
            Image("Logo")
                .resizable()
                .interpolation(.none)
                .frame(width: 120, height: 120)
                .clipShape(RoundedRectangle(cornerRadius: 26, style: .continuous))
            ProgressView()
                .tint(.ppAccent)
            Text("Looking for your head…")
                .foregroundColor(.ppDim)
        }
    }
}

struct NotFoundView: View {
    @EnvironmentObject var head: HeadFinder
    @State private var address = ""

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 16) {
                Image("Logo")
                    .resizable()
                    .interpolation(.none)
                    .frame(width: 84, height: 84)
                    .clipShape(RoundedRectangle(cornerRadius: 20, style: .continuous))
                    .padding(.top, 40)
                Text("Can't find your head")
                    .font(.largeTitle.bold())
                VStack(alignment: .leading, spacing: 10) {
                    tip("1.circle.fill", "Turn the head on and give the Pi about 30 seconds to start.")
                    tip("2.circle.fill", "Join the same Wi-Fi as the Pi, or its own hotspot called \"ProtoPanda\" in Settings → Wi-Fi.")
                    tip("3.circle.fill", "If iPhone asked to find devices on your local network, allow it (Settings → ProtoPanda → Local Network).")
                }
                .padding(14)
                .background(Color.ppCard)
                .clipShape(RoundedRectangle(cornerRadius: 16, style: .continuous))

                Button(action: { head.search() }) {
                    Text("Try again")
                        .fontWeight(.semibold)
                        .frame(maxWidth: .infinity, minHeight: 50)
                }
                .buttonStyle(.borderedProminent)
                .tint(.ppAccent)
                .foregroundColor(.black)

                Text("Or type the Pi's address")
                    .font(.footnote)
                    .foregroundColor(.ppDim)
                    .padding(.top, 8)
                HStack {
                    TextField("proto.local or 192.168.1.50", text: $address)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .disableAutocorrection(true)
                        .submitLabel(.go)
                        .onSubmit(connect)
                        .padding(12)
                        .background(Color.ppCard)
                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                    Button("Connect", action: connect)
                        .buttonStyle(.bordered)
                        .disabled(address.trimmingCharacters(in: .whitespaces).isEmpty)
                }
                Text("Tried: " + head.candidates.joined(separator: ", "))
                    .font(.caption)
                    .foregroundColor(.ppDim)
            }
            .padding(20)
        }
        .onAppear { address = head.customHost }
    }

    private func connect() {
        head.useCustomHost(address)
    }

    private func tip(_ icon: String, _ text: String) -> some View {
        HStack(alignment: .top, spacing: 10) {
            Image(systemName: icon).foregroundColor(.ppAccent)
            Text(text).font(.subheadline)
        }
    }
}
