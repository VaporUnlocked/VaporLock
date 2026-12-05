static void runAutoTuneDrillTests() {
    auto run = [](const std::string& wire) {
        std::istringstream input(wire);
        std::ostringstream output;
        return std::pair{auto_tune::runDrills(input,output),output.str()};
    };
    const std::string header = "1.04 1.05 34 48 16.7 8 150 12345 2 0 0 0 0 1\n";
    const auto [status, output] = run(header + "score\n");
    require(status == 0 && output.find("\"episodes\":10") != std::string::npos,
            "native Auto-Tune did not complete all five drill types on two seeds");
    require(run(header + "score\nscore\n").second == output+output,
            "candidate scoring shared state between native drills");
    const auto [disabled, missed] = run(header + "gain\t0\nscore\n");
    require(disabled == 0 && missed.find("\"missed\":10,") != std::string::npos,
            "idle output counted as successful dummy acquisition");
    const auto [narrow, blind] = run(header + "acquisition_radius\t1\nscore\n");
    require(narrow == 0 && blind.find("\"coverage\":0,") != std::string::npos,
            "shrinking grab range removed the scorer's intended targets");
    require(run("garbage\nscore\n").first == 2 && run(header+"bogus\t1\nscore\n").first == 2,
            "invalid drill input produced a valid-looking profile score");
    const auto [xbox,result] = run("1 1 38 50 16 9 150 11 1 1 600 520 .2 1.5\nscore\n");
    require(xbox == 0 && result.find("\"episodes\":5") != std::string::npos,
            "Xbox drill did not use the physical stick velocity fixture");
}

