"use client";

import { MonitorIcon, MoonIcon, SettingsIcon, SparklesIcon, SunIcon } from "lucide-react";
import { useLocalSetting } from "@/hooks/use-local-setting";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import { Menu, MenuGroup, MenuGroupLabel, MenuItem, MenuPopup, MenuRadioGroup, MenuRadioItem, MenuSeparator, MenuTrigger } from "@/components/ui/menu";
import { UserAvatar } from "@/components/user-avatar";
import { type Theme, useTheme } from "@/hooks/use-theme";

const THEMES: { value: Theme; label: string; icon: typeof SunIcon }[] = [
  { value: "light", label: "Light", icon: SunIcon },
  { value: "dark", label: "Dark", icon: MoonIcon },
  { value: "system", label: "System", icon: MonitorIcon },
];

export function UserMenu() {
  const router = useRouter();
  const { theme, setTheme } = useTheme();
  const [motion, setMotion] = useLocalSetting<"lively" | "off">("motion", "lively");
  return (
    <Menu>
      <MenuTrigger render={<Button aria-label="Account menu" className="rounded-full" size="icon-sm" variant="ghost" />}>
        <UserAvatar className="size-7 rounded-full" name="You" />
      </MenuTrigger>
      <MenuPopup align="end" className="w-52">
        <MenuItem onClick={() => router.push("/settings")}>
          <SettingsIcon /> Settings
        </MenuItem>
        <MenuItem onClick={() => router.push("/settings/ai-providers")}>
          <SparklesIcon /> AI providers
        </MenuItem>
        <MenuSeparator />
        <MenuGroup>
          <MenuGroupLabel>Theme</MenuGroupLabel>
          <MenuRadioGroup onValueChange={(value) => setTheme(value as Theme)} value={theme}>
          {THEMES.map(({ value, label, icon: ThemeIcon }) => (
            <MenuRadioItem closeOnClick key={value} value={value}>
              <ThemeIcon className="size-4" /> {label}
            </MenuRadioItem>
          ))}
          </MenuRadioGroup>
        </MenuGroup>
        <MenuSeparator />
        <MenuGroup>
          <MenuGroupLabel>Motion</MenuGroupLabel>
          <MenuRadioGroup
            onValueChange={(value) => {
              document.documentElement.dataset.motionLevel = value as string;
              setMotion(value as "lively" | "off");
            }}
            value={motion}
          >
            <MenuRadioItem closeOnClick value="lively">Lively</MenuRadioItem>
            <MenuRadioItem closeOnClick value="off">Off</MenuRadioItem>
          </MenuRadioGroup>
        </MenuGroup>
      </MenuPopup>
    </Menu>
  );
}
