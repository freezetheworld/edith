import { Avatar, AvatarFallback, AvatarImage } from "@/components/ui/avatar";
import { initials } from "@/lib/format";
import { cn } from "@/lib/utils";

export function Face({ person }: { person: { displayName: string; avatarUrl?: string | null } }) {
  if (!person.avatarUrl) return <>{initials(person.displayName)}</>;
  // eslint-disable-next-line @next/next/no-img-element -- an authenticated API image, not a static asset
  return <img alt="" className="size-full rounded-[inherit] object-cover" src={person.avatarUrl} />;
}

export function UserAvatar({ name, src, className, fallbackClassName }: { name: string; src?: string | null; className?: string; fallbackClassName?: string }) {
  return (
    <Avatar className={cn("size-8 rounded-lg", className)}>
      {src && <AvatarImage alt="" src={src} />}
      <AvatarFallback className={cn("rounded-[inherit] text-xs", fallbackClassName)}>{initials(name)}</AvatarFallback>
    </Avatar>
  );
}
