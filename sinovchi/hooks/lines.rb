# Qaysi satr va metod yurganini yozadi: RUBYOPT orqali har Ruby jarayonida o'zi yuklanadi. Gem ishlatilmaydi: Bundler tanlagan versiyaga xalal bermasin.
if (out = ENV["SINOVCHI_LINES"]) && (root = ENV["SINOVCHI_LINES_ROOT"])
  require "coverage"
  if Coverage.respond_to?(:supported?) && !Coverage.running?
    Coverage.start(lines: true, methods: true)
    at_exit do
      root = File.join(File.realpath(root), "")
      text = +""
      (Coverage.running? ? Coverage.peek_result : {}).each do |path, got|
        full = File.realpath(path) rescue next
        next unless full.start_with?(root) && !full.include?("\n")
        text << "F\t#{full.delete_prefix(root)}\n"
        (got[:lines] || []).each_with_index { |n, i| text << "L\t#{i + 1}\t#{n}\n" if n }
        (got[:methods] || {}).each { |(_, _, a, _, b, _), n| text << "M\t#{a}\t#{b}\t#{n}\n" }
      end
      File.binwrite(File.join(out, "#{Process.pid}.rb.txt"), text)
    rescue SystemCallError
      nil
    end
  end
end
