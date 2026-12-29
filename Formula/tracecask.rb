class Tracecask < Formula
  desc "Zero-Docker local LLM trace studio with exact decimal costs and spend guardrails"
  homepage "https://github.com/YoouC1/tracecask"
  version "0.4.0"
  license "MIT"

  on_macos do
    on_arm do
      url "https://github.com/YoouC1/tracecask/releases/download/v#{version}/tracecask-#{version}-darwin-aarch64.tar.gz"
      sha256 "REPLACE_WITH_DARWIN_AARCH64_SHA256"
    end
    on_intel do
      url "https://github.com/YoouC1/tracecask/releases/download/v#{version}/tracecask-#{version}-darwin-x86_64.tar.gz"
      sha256 "REPLACE_WITH_DARWIN_X86_64_SHA256"
    end
  end

  on_linux do
    on_intel do
      url "https://github.com/YoouC1/tracecask/releases/download/v#{version}/tracecask-#{version}-linux-x86_64.tar.gz"
      sha256 "REPLACE_WITH_LINUX_X86_64_SHA256"
    end
    on_arm do
      url "https://github.com/YoouC1/tracecask/releases/download/v#{version}/tracecask-#{version}-linux-aarch64.tar.gz"
      sha256 "REPLACE_WITH_LINUX_AARCH64_SHA256"
    end
  end

  def install
    bin.install "tracecask"
  end

  test do
    assert_match "tracecask", shell_output("#{bin}/tracecask version")
  end
end
