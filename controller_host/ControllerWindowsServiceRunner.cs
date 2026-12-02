using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.Principal;

namespace VaporLockControllerHost;

internal static class ControllerWindowsServiceRunner
{
    internal static int Run(Func<CancellationToken, Task> serve)
    {
        using var identity = WindowsIdentity.GetCurrent();
        if (!identity.IsSystem) throw new UnauthorizedAccessException("Windows must start the installed controller service.");
        using var stop = new CancellationTokenSource();
        var result = 0;
        IntPtr statusHandle = IntPtr.Zero;
        uint HandleControl(uint code, uint _, IntPtr eventData, IntPtr context)
        {
            if (code is 1 or 5) stop.Cancel();
            return 0;
        }
        ControllerHandler handler = HandleControl;
        void Main(uint count, IntPtr arguments)
        {
            statusHandle = RegisterServiceCtrlHandlerExW(ControllerSessionServiceRegistration.Name, handler, IntPtr.Zero);
            if (statusHandle == IntPtr.Zero) { result = 1; return; }
            Status(4, 5, 0);
            try { serve(stop.Token).GetAwaiter().GetResult(); }
            catch (OperationCanceledException) when (stop.IsCancellationRequested) { }
            catch (Exception error)
            {
                Console.Error.WriteLine(error.Message);
                result = 1;
            }
            finally { Status(1, 0, result == 0 ? 0u : 1064u); }
        }
        void Status(uint state, uint controls, uint statusCode)
        {
            var status = new ServiceStatus { Type = 0x10, State = state, Controls = controls, Exit = statusCode };
            SetServiceStatus(statusHandle, ref status);
        }

        var table = new[] { new ServiceEntry { Name = ControllerSessionServiceRegistration.Name, Main = Main },
            new ServiceEntry() };
        if (!StartServiceCtrlDispatcherW(table)) throw new Win32Exception(Marshal.GetLastWin32Error());
        GC.KeepAlive(handler);
        GC.KeepAlive(table);
        return result;
    }

    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    private delegate void ServiceMain(uint argc, IntPtr argv);
    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    private delegate uint ControllerHandler(uint control, uint eventType, IntPtr data, IntPtr context);
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] private struct ServiceEntry
    { public string? Name; public ServiceMain? Main; }
    [StructLayout(LayoutKind.Sequential)] private struct ServiceStatus
    { public uint Type, State, Controls, Exit, ServiceExit, Checkpoint, WaitHint; }
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern bool StartServiceCtrlDispatcherW([In] ServiceEntry[] table);
    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, ExactSpelling = true, SetLastError = true)]
    private static extern IntPtr RegisterServiceCtrlHandlerExW(string name, ControllerHandler handler, IntPtr context);
    [DllImport("advapi32.dll", ExactSpelling = true)]
    private static extern bool SetServiceStatus(IntPtr statusHandle, ref ServiceStatus status);
}
