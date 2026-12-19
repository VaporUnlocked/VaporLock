// Inert x64 DLL fixture for the KMBox A loader and error paths. No device I/O.
extern "C" __declspec(dllexport) int __cdecl KM_init(int vendor, int product) {
    return vendor == 111 && product == 222 ? 0 : -1;
}
extern "C" __declspec(dllexport) int __cdecl KM_move(int x, int y) {
    return x == -32768 && y == 32767 ? 0 : -1;
}
