import Foundation
import Security

func fail(_ message: String, _ status: OSStatus? = nil) -> Never {
    if let status = status {
        fputs("[Chengxu] \(message): \(status)\n", stderr)
    } else {
        fputs("[Chengxu] \(message)\n", stderr)
    }
    exit(1)
}

let arguments = CommandLine.arguments
guard arguments.count == 4 else {
    fail("Usage: keychain-helper <store|read|delete> <service> <account>")
}

let action = arguments[1]
let service = arguments[2]
let account = arguments[3]

let query: [String: Any] = [
    kSecClass as String: kSecClassGenericPassword,
    kSecAttrService as String: service,
    kSecAttrAccount as String: account
]

switch action {
case "store":
    let secret = FileHandle.standardInput.readDataToEndOfFile()
    guard !secret.isEmpty else {
        fail("No credential was provided on stdin")
    }

    SecItemDelete(query as CFDictionary)

    var item = query
    item[kSecValueData as String] = secret
    item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly

    let status = SecItemAdd(item as CFDictionary, nil)
    guard status == errSecSuccess else {
        fail("Could not store credential in Keychain", status)
    }
    print("Credential stored in macOS Keychain.")

case "read":
    var readQuery = query
    readQuery[kSecReturnData as String] = true
    readQuery[kSecMatchLimit as String] = kSecMatchLimitOne

    var result: CFTypeRef?
    let status = SecItemCopyMatching(readQuery as CFDictionary, &result)
    guard status == errSecSuccess else {
        fail("Could not read credential from Keychain", status)
    }
    guard let secret = result as? Data else {
        fail("Keychain returned an invalid credential")
    }
    FileHandle.standardOutput.write(secret)

case "delete":
    let status = SecItemDelete(query as CFDictionary)
    guard status == errSecSuccess || status == errSecItemNotFound else {
        fail("Could not delete credential from Keychain", status)
    }
    print("Keychain credential deleted.")

default:
    fail("Unsupported action: \(action)")
}
