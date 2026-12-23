import CoreBluetooth
import Foundation

/// A direct Bluetooth link from the phone to the head's ESP32 (its BLE UART, service 73cf57c7-…),
/// next to the Wi-Fi link through the Pi. It needs no Wi-Fi, no Pi and no hotspot: as long as the phone
/// is within ~10 m of the head it stays connected, and iOS reconnects by itself when it comes back in range.
///
/// It speaks the same JSON lines the Pi uses ({"cmd":"face","i":3} ...). The head answers with status,
/// face list and reply lines as notifications (head firmware pp-20261212e or newer; older firmware
/// ignores the commands). Safe commands only: faces, brightness, LEDs, fan, mic, boop, favourites,
/// the OLED menu buttons and games. Restarts and firmware updates stay Wi-Fi only.
/// Everything runs on the main queue (CBCentralManager is created with queue: .main).
final class HeadBLE: NSObject, ObservableObject {
    static let shared = HeadBLE()
    static let service = CBUUID(string: "73cf57c7-6797-46e8-8202-dc5e7f956b57")

    enum State: Equatable { case off, unauthorized, unsupported, scanning, connecting, connected }

    @Published private(set) var state: State = .off
    @Published private(set) var name = ""
    @Published var faces: [String] = []
    @Published var status: [String: Any] = [:]
    /// true once the head answered a command over Bluetooth (older firmware never does).
    @Published private(set) var speaksPi = false
    @Published var enabled: Bool {
        didSet {
            UserDefaults.standard.set(enabled, forKey: "bleEnabled")
            if enabled { start() } else { stopAll() }
        }
    }

    private var central: CBCentralManager?
    private var peripheral: CBPeripheral?
    private var rx: CBCharacteristic?          // phone -> head (write)
    private var tx: CBCharacteristic?          // head -> phone (notify)
    private var inbox = Data()
    private var queue: [Data] = []
    private var lastAsk = Date.distantPast
    private var asksLeft = 0
    private let savedKey = "blePeripheral"

    var connected: Bool { state == .connected && rx != nil }

    override init() {
        _enabled = Published(initialValue: UserDefaults.standard.object(forKey: "bleEnabled") as? Bool ?? true)
        super.init()
    }

    /// Call once at launch. Asks for Bluetooth permission the first time.
    func start() {
        guard enabled else { return }
        if state == .connected { return }
        if central == nil {
            central = CBCentralManager(delegate: self, queue: .main,
                                       options: [CBCentralManagerOptionShowPowerAlertKey: false])
        } else {
            connectOrScan()
        }
    }

    private func stopAll() {
        central?.stopScan()
        if let p = peripheral { central?.cancelPeripheralConnection(p) }
        peripheral = nil; rx = nil; tx = nil
        state = .off
    }

    // MARK: sending

    /// Sends one command line. Returns false when there is no Bluetooth link.
    @discardableResult
    func send(_ body: [String: Any]) -> Bool {
        guard connected, let p = peripheral, let rx = rx,
              var data = try? JSONSerialization.data(withJSONObject: body) else { return false }
        data.append(0x0A)
        let max = Swift.max(20, p.maximumWriteValueLength(for: .withoutResponse))
        var i = 0
        while i < data.count {
            queue.append(data.subdata(in: i..<Swift.min(i + max, data.count)))
            i += max
        }
        pump(p, rx)
        return true
    }

    private func pump(_ p: CBPeripheral, _ rx: CBCharacteristic) {
        let type: CBCharacteristicWriteType = rx.properties.contains(.writeWithoutResponse) ? .withoutResponse : .withResponse
        while !queue.isEmpty {
            if type == .withoutResponse && !p.canSendWriteWithoutResponse { return }   // continues in peripheralIsReady
            p.writeValue(queue.removeFirst(), for: rx, type: type)
        }
    }

    /// Asks for the face list and the current state (at most every 2 s).
    func refresh() {
        guard connected, Date().timeIntervalSince(lastAsk) > 2 else { return }
        lastAsk = Date()
        send(["cmd": "faces"])
        send(["cmd": "status"])
    }

    // MARK: receiving: newline-separated JSON objects, split across notifications

    private func received(_ chunk: Data) {
        inbox.append(chunk)
        if inbox.count > 8192 { inbox.removeAll() }
        while let nl = inbox.firstIndex(of: 0x0A) {
            let line = inbox.subdata(in: inbox.startIndex..<nl)
            inbox.removeSubrange(inbox.startIndex...nl)
            guard let obj = (try? JSONSerialization.jsonObject(with: line)) as? [String: Any] else { continue }
            switch obj["type"] as? String {
            case "status": status = obj; speaksPi = true
            case "faces": if let n = obj["names"] as? [String] { faces = n; speaksPi = true }
            case "reply": speaksPi = true
            default: break
            }
        }
    }

    private func connectOrScan() {
        guard let c = central, c.state == .poweredOn, peripheral == nil else { return }
        // The head we used last time: connect straight away (iOS waits for it to come in range).
        if let s = UserDefaults.standard.string(forKey: savedKey), let id = UUID(uuidString: s),
           let known = c.retrievePeripherals(withIdentifiers: [id]).first {
            use(known)
            // Not there? It may be a different head (or the board was replaced): look around as well.
            DispatchQueue.main.asyncAfter(deadline: .now() + 6) { [weak self] in
                guard let self = self, self.enabled, self.state == .connecting, c.state == .poweredOn else { return }
                c.scanForPeripherals(withServices: [HeadBLE.service], options: nil)
            }
            return
        }
        // Already connected by the system (another app)?
        if let p = c.retrieveConnectedPeripherals(withServices: [HeadBLE.service]).first {
            use(p)
            return
        }
        state = .scanning
        c.scanForPeripherals(withServices: [HeadBLE.service], options: nil)
    }

    private func use(_ p: CBPeripheral) {
        peripheral = p
        p.delegate = self
        name = p.name ?? "ProtoPanda"
        state = .connecting
        central?.connect(p, options: nil)    // no timeout: completes whenever the head is reachable
    }
}

extension HeadBLE: CBCentralManagerDelegate {
    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        switch central.state {
        case .poweredOn: self.connectOrScan()
        case .unauthorized: self.state = .unauthorized
        case .unsupported: self.state = .unsupported
        default:
            self.state = .off
            self.peripheral = nil; self.rx = nil; self.tx = nil
        }
    }

    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
                                    advertisementData: [String: Any], rssi RSSI: NSNumber) {
        if let old = self.peripheral {
            guard self.state == .connecting, old.identifier != peripheral.identifier else { return }
            central.cancelPeripheralConnection(old)      // the saved head isn't here, this one is
            self.peripheral = nil
        }
        central.stopScan()
        self.use(peripheral)
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        central.stopScan()
        UserDefaults.standard.set(peripheral.identifier.uuidString, forKey: self.savedKey)
        self.name = peripheral.name ?? self.name
        peripheral.discoverServices([HeadBLE.service])
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: Error?) {
        self.lost(central, peripheral)
    }

    func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral, error: Error?) {
        self.lost(central, peripheral)
    }

    private func lost(_ central: CBCentralManager, _ p: CBPeripheral) {
        guard p.identifier == peripheral?.identifier else { return }      // one we already let go of
        rx = nil; tx = nil; queue.removeAll(); inbox.removeAll()
        guard enabled, central.state == .poweredOn else { state = .off; return }
        // Reconnect: a pending connect has no timeout, so this finishes as soon as the head is back in range.
        state = .connecting
        central.connect(p, options: nil)
    }
}

extension HeadBLE: CBPeripheralDelegate {
    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        guard let s = peripheral.services?.first(where: { $0.uuid == HeadBLE.service }) else {
            // Not our head after all (the saved one may have changed): forget it and scan again.
            UserDefaults.standard.removeObject(forKey: self.savedKey)
            self.central?.cancelPeripheralConnection(peripheral)
            self.peripheral = nil
            self.connectOrScan()
            return
        }
        peripheral.discoverCharacteristics(nil, for: s)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        // The head's RX/TX UUIDs can be changed in its settings, so pick them by what they can do.
        for c in service.characteristics ?? [] {
            if c.properties.contains(.notify) { self.tx = c; peripheral.setNotifyValue(true, for: c) }
            if c.properties.contains(.write) || c.properties.contains(.writeWithoutResponse) { self.rx = c }
        }
        if self.rx != nil {
            self.state = .connected
            self.lastAsk = .distantPast
            self.asksLeft = 6
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { [weak self] in self?.askUntilAnswered() }
        }
    }

    /// The first question can get lost while the link is still settling: ask again until faces arrive.
    private func askUntilAnswered() {
        guard connected, asksLeft > 0, faces.isEmpty || status.isEmpty else { return }
        asksLeft -= 1
        lastAsk = .distantPast
        refresh()
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.5) { [weak self] in self?.askUntilAnswered() }
    }

    /// Replies are on: from here the head's answers reach us, so ask straight away.
    func peripheral(_ peripheral: CBPeripheral, didUpdateNotificationStateFor characteristic: CBCharacteristic, error: Error?) {
        if characteristic.isNotifying { lastAsk = .distantPast; refresh() }
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic, error: Error?) {
        guard let v = characteristic.value else { return }
        self.received(v)
    }

    func peripheralIsReady(toSendWriteWithoutResponse peripheral: CBPeripheral) {
        if let rx = self.rx { self.pump(peripheral, rx) }
    }
}
