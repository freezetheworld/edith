import { AgentEventsProvider } from "@/components/agent-events";
import { ChannelsProvider } from "@/components/channels/channels-window";
import { MonitorProvider, MonitorRail } from "@/components/monitor/monitor-host";
import { Navbar } from "@/components/navbar/navbar";
import { CommandPaletteProvider } from "@/components/navbar/command-palette";
import { ToastProvider } from "@/components/ui/toast";

export default function AppLayout({ children, modal }: { children: React.ReactNode; modal: React.ReactNode }) {
  return (
    <ToastProvider>
      <AgentEventsProvider>
      <MonitorProvider>
      <ChannelsProvider>
      <CommandPaletteProvider>
        <div className="flex min-h-full">
          <MonitorRail />
          <div className="flex min-w-0 flex-1 flex-col">
            <Navbar />
            <main className="min-w-0 flex-1" id="content">
              {children}
            </main>
            {modal}
          </div>
        </div>
      </CommandPaletteProvider>
      </ChannelsProvider>
      </MonitorProvider>
      </AgentEventsProvider>
    </ToastProvider>
  );
}
