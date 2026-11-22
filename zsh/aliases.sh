alias l="exa -la"
alias ls="exa -l"
alias dlc="$CONFIG/scripts/copyLastDownload.sh"
alias e="$CONFIG/scripts/runEmacsClientInPwd.sh"

alias g="git"
alias ga="git add"
alias gd="git diff"
alias gc="git commit"
alias gca="git commit --amend"
alias gdn="git diff --color-words --no-ext-diff"
alias gdc="git diff --staged"
alias gdh="git log --follow -p --"
alias gp="git push"
alias gpu="git pull"
alias gs="git status"
alias gsu="git submodule update --recursive --remote"
alias gr="git reset"
alias ggr="$CONFIG/scripts/gitGrep.sh"
alias co="git checkout"
alias gpf="git push --force-with-lease"
alias gl="git log"
alias gdm="git diff ORIG_HEAD MERGE_HEAD"
alias gri="git rebase -i"
alias gsw="git switch"
alias rs="git restore"

alias agg="rga-fzf"

alias glo="forgit::log"
alias gdf="forgit::diff"
alias gaf="forgit::add"
alias cof="forgit::checkout::file"
alias cob="forgit::checkout::branch"
alias grh="forgit::reset::head"

alias im="viewnior"
alias imt="kitty +kitten icat"

alias ka="killall"
alias shut="sudo shutdown -h 0"

alias timer="$CONFIG/scripts/timer"
alias al="$CONFIG/scripts/alarm-led"

alias se="$CONFIG/scripts/docsearch $HOME/docs"

alias canibuy="bash ~/resource/finances/showBudget"

alias transfer="rsync --archive --stats --progress --human-readable"
alias k="$CONFIG/scripts/killProcess.sh"
alias kk="$CONFIG/scripts/killKillProcess.sh"
alias cat="bat"

alias cp='cp -v'

alias mb="make build -j 12"

alias wget="wget --hsts-file=\"$XDG_DATA_HOME/wget-hsts\""

alias copy="xclip -selection clipboard"
alias paste="xsel --clipboard"

alias nrb="sudo nixos-rebuild switch --flake ~/dev/config/nixos#laptop"
alias nrbpc="sudo nixos-rebuild switch --flake ~/dev/config/nixos#andreas-pc"
alias update-nix="nix flake update --flake ~/dev/config/nixos nixpkgs-personal"
alias update-nix-andreas="nix flake update --flake ~/dev/config/nixos nixpkgs-andreas"
alias add="$CONFIG/scripts/add-andreas-software.sh"
alias remove="$CONFIG/scripts/remove-andreas-software.sh"
function ns() { 
    nix shell nixpkgs#$1
}

# alias google-chrome-stable='google-chrome-stable --use-vulkan --enable-features=Vulkan,VaapiVideoEncoder'

# Codex modes
alias cc="codex --sandbox read-only --ask-for-approval on-request"
alias ce="codex resume --last --sandbox workspace-write --ask-for-approval on-request"
