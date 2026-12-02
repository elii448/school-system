import { forwardRef } from "react";

import { cn } from "@/lib/utils";

export type InputProps = React.InputHTMLAttributes<HTMLInputElement>;

export const Input = forwardRef<HTMLInputElement, InputProps>(({ className, ...props }, ref) => (
  <input
    ref={ref}
    className={cn(
      "h-10 w-full rounded-md border border-zinc-300 bg-white px-3 text-sm text-zinc-900",
      "placeholder:text-zinc-400 focus:border-zinc-500 disabled:cursor-not-allowed disabled:bg-zinc-100",
      "aria-[invalid=true]:border-danger",
      className,
    )}
    {...props}
  />
));

Input.displayName = "Input";
